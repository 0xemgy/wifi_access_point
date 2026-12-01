"""Configuration workflow: working copy -> validate -> apply -> (rollback) -> revision history.

The radios/uplinks/networks tables are the editable working copy. Every apply attempt stores a
snapshot as a `ConfigRevision`. "Unapplied changes" = difference between the working copy and the
latest successfully applied revision.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as OrmSession

from wap.backends.base import ApplyError, BackendError
from wap.core.models import DesiredBss, DesiredRadio, DesiredState, ValidationResult
from wap.core.validate import validate_state
from wap.db.models import ConfigRevision, Network, Radio, Uplink
from wap.security.crypto import SecretBox
from wap.security.redact import secrets_registry
from wap.services import audit
from wap.timeutil import utcnow

if TYPE_CHECKING:
    from wap.context import AppContext

log = logging.getLogger("wap.config")

SNAPSHOT_VERSION = 1
RADIO_FIELDS = ("enabled", "band", "channel", "width", "tx_power_dbm", "position")
NETWORK_FIELDS = ("ssid", "enabled", "security", "hidden", "radio_id", "uplink_id", "position")


# --------------------------------------------------------------------------- snapshots


def build_snapshot(db: OrmSession) -> dict[str, Any]:
    radios = db.scalars(select(Radio).order_by(Radio.position)).all()
    uplinks = db.scalars(select(Uplink).order_by(Uplink.id)).all()
    networks = db.scalars(select(Network).order_by(Network.radio_id, Network.position)).all()
    return {
        "version": SNAPSHOT_VERSION,
        "radios": [
            {
                "id": r.id,
                "name": r.name,
                "position": r.position,
                "enabled": r.enabled,
                "band": r.band,
                "channel": r.channel,
                "width": r.width,
                "tx_power_dbm": r.tx_power_dbm,
            }
            for r in radios
        ],
        "uplinks": [{"id": u.id, "label": u.label} for u in uplinks],
        "networks": [
            {
                "id": n.id,
                "ssid": n.ssid,
                "enabled": n.enabled,
                "security": n.security,
                "passphrase_enc": base64.b64encode(n.passphrase_enc).decode(),
                "hidden": n.hidden,
                "radio_id": n.radio_id,
                "uplink_id": n.uplink_id,
                "position": n.position,
            }
            for n in networks
        ],
    }


def desired_from_snapshot(
    snapshot: dict[str, Any], secrets: SecretBox, country_code: str | None
) -> DesiredState:
    nets_by_radio: dict[str, list[dict[str, Any]]] = {}
    for n in snapshot["networks"]:
        if n["enabled"]:
            nets_by_radio.setdefault(n["radio_id"], []).append(n)
    radios = []
    for r in sorted(snapshot["radios"], key=lambda x: x["position"]):
        nets = sorted(nets_by_radio.get(r["id"], []), key=lambda x: x["position"])
        bss = []
        for n in nets:
            passphrase = secrets.decrypt(base64.b64decode(n["passphrase_enc"]))
            secrets_registry.add(passphrase)
            bss.append(
                DesiredBss(
                    network_id=n["id"],
                    ssid=n["ssid"],
                    security=n["security"],
                    passphrase=passphrase,
                    uplink=n["uplink_id"],
                    hidden=n["hidden"],
                )
            )
        radios.append(
            DesiredRadio(
                radio_id=r["id"],
                ifname=f"wap{r['position']}",
                enabled=r["enabled"],
                band=r["band"],
                channel=r["channel"],
                width=r["width"],
                tx_power_dbm=r["tx_power_dbm"],
                networks=tuple(bss),
            )
        )
    return DesiredState(radios=tuple(radios), country_code=country_code)


def latest_revision(db: OrmSession, state: str | None = "applied") -> ConfigRevision | None:
    q = select(ConfigRevision).order_by(ConfigRevision.id.desc()).limit(1)
    if state:
        q = q.where(ConfigRevision.state == state)
    return db.scalars(q).first()


def diff_snapshots(
    old: dict[str, Any] | None, new: dict[str, Any], secrets: SecretBox
) -> list[dict[str, Any]]:
    """List of effective changes between two snapshots (labels/names are cosmetic and ignored)."""
    changes: list[dict[str, Any]] = []
    old = old or {"radios": [], "networks": []}

    old_r = {r["id"]: r for r in old["radios"]}
    for r in new["radios"]:
        prev = old_r.get(r["id"])
        if prev is None:
            changes.append(
                {"kind": "radio", "id": r["id"], "label": r["name"], "change": "added", "fields": []}
            )
            continue
        fields = [f for f in RADIO_FIELDS if prev.get(f) != r.get(f)]
        if fields:
            changes.append(
                {"kind": "radio", "id": r["id"], "label": r["name"], "change": "modified", "fields": fields}
            )

    old_n = {n["id"]: n for n in old["networks"]}
    new_ids = set()
    for n in new["networks"]:
        new_ids.add(n["id"])
        prev = old_n.get(n["id"])
        if prev is None:
            changes.append(
                {"kind": "network", "id": n["id"], "label": n["ssid"], "change": "added", "fields": []}
            )
            continue
        fields = [f for f in NETWORK_FIELDS if prev.get(f) != n.get(f)]
        if prev["passphrase_enc"] != n["passphrase_enc"] and _decrypt_b64(secrets, prev) != _decrypt_b64(
            secrets, n
        ):
            fields.append("passphrase")
        if fields:
            changes.append(
                {"kind": "network", "id": n["id"], "label": n["ssid"], "change": "modified", "fields": fields}
            )
    for nid, n in old_n.items():
        if nid not in new_ids:
            changes.append(
                {"kind": "network", "id": nid, "label": n["ssid"], "change": "removed", "fields": []}
            )
    return changes


def _decrypt_b64(secrets: SecretBox, net: dict[str, Any]) -> str:
    return secrets.decrypt(base64.b64decode(net["passphrase_enc"]))


def load_snapshot_into_working_copy(
    db: OrmSession, snapshot: dict[str, Any], secrets: SecretBox, reencrypt: bool = False
) -> None:
    """Replace the working copy with a snapshot. Radios are matched by id; unknown radios are created.

    With `reencrypt=True`, `passphrase` (plain text, from an export file) is used instead of `passphrase_enc`.
    """
    if snapshot.get("version") != SNAPSHOT_VERSION:
        raise ValueError("Unsupported snapshot version.")
    db.execute(delete(Network))
    db.flush()
    radios = {r.id: r for r in db.scalars(select(Radio))}
    # free positions first to avoid unique conflicts while reassigning
    for r in radios.values():
        r.position = -1000 - r.position
    db.flush()
    used_positions = set()
    for item in snapshot["radios"]:
        radio = radios.get(item["id"])
        if radio is None:
            radio = Radio(id=item["id"], name=item.get("name", item["id"]))
            db.add(radio)
            radios[item["id"]] = radio
        for f in ("name", "enabled", "band", "channel", "width", "tx_power_dbm", "position"):
            if f in item:
                setattr(radio, f, item[f])
        used_positions.add(radio.position)
    next_pos = max(used_positions, default=-1) + 1
    for radio in radios.values():
        if radio.position is None or radio.position < 0:
            radio.position = next_pos
            next_pos += 1
    uplinks = {u.id: u for u in db.scalars(select(Uplink))}
    for item in snapshot.get("uplinks", []):
        up = uplinks.get(item["id"])
        if up is None:
            up = Uplink(id=item["id"])
            db.add(up)
            uplinks[item["id"]] = up
        up.label = item.get("label", item["id"])
    db.flush()
    for n in snapshot["networks"]:
        if n["uplink_id"] not in uplinks:
            new_uplink = Uplink(id=n["uplink_id"], label=n["uplink_id"])
            db.add(new_uplink)
            uplinks[n["uplink_id"]] = new_uplink
            db.flush()
        enc = secrets.encrypt(n["passphrase"]) if reencrypt else base64.b64decode(n["passphrase_enc"])
        db.add(
            Network(
                id=n["id"],
                ssid=n["ssid"],
                enabled=n["enabled"],
                security=n["security"],
                passphrase_enc=enc,
                hidden=n.get("hidden", False),
                radio_id=n["radio_id"],
                uplink_id=n["uplink_id"],
                position=n.get("position", 0),
            )
        )
    db.flush()


# --------------------------------------------------------------------------- apply manager

ApplyPhase = Literal["idle", "validating", "applying", "rolling_back"]
ApplyResult = Literal["none", "success", "validation_failed", "failed", "rolled_back", "rollback_failed"]


@dataclass
class ApplyStatus:
    phase: ApplyPhase = "idle"
    last_result: ApplyResult = "none"
    message: str = ""
    revision_id: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    issues: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "last_result": self.last_result,
            "message": self.message,
            "revision_id": self.revision_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "issues": self.issues,
        }


_REVISION_RESULT: dict[str, ApplyResult] = {
    "applied": "success",
    "rolled_back": "rolled_back",
    "failed": "rollback_failed",
    "pending": "failed",
}


class ApplyManager:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self.status = ApplyStatus()
        self._lock = threading.Lock()

    # -- helpers ---------------------------------------------------------------

    def desired_from_working_copy(self, db: OrmSession) -> tuple[dict[str, Any], DesiredState]:
        snapshot = build_snapshot(db)
        return snapshot, desired_from_snapshot(snapshot, self.ctx.secrets, self.ctx.settings.country_code)

    def validate(self, db: OrmSession) -> ValidationResult:
        _, desired = self.desired_from_working_copy(db)
        return validate_state(desired, self.ctx.backend.capabilities(), self.ctx.backend.uplinks())

    def changes(self, db: OrmSession) -> list[dict[str, Any]]:
        applied = latest_revision(db)
        return diff_snapshots(applied.snapshot if applied else None, build_snapshot(db), self.ctx.secrets)

    # -- startup ---------------------------------------------------------------

    def restore_on_startup(self, wait_seconds: float = 0.0, retry_interval: float = 2.0) -> None:
        """Bring the backend to the last applied configuration (e.g. after a reboot).

        `wait_seconds`: keep retrying this long while the backend is unreachable (at boot the web app
        may start before the helper's socket exists, or the WiFi card is moved into the container by a
        Proxmox hookscript only after the container started).
        """
        with self.ctx.db.transaction() as db:
            last_any = latest_revision(db, state=None)
            applied = latest_revision(db)
            if last_any is not None:
                self.status.last_result = _REVISION_RESULT.get(last_any.state, "none")
                self.status.revision_id = last_any.id
                self.status.message = last_any.message
            if last_any is not None and last_any.state == "pending":
                last_any.state = "failed"
                last_any.message = "Interrupted (service restarted during apply)."
            if applied is None:
                return
            desired = desired_from_snapshot(
                applied.snapshot, self.ctx.secrets, self.ctx.settings.country_code
            )
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                with self._lock:  # never overlap with an apply started by a user
                    self.ctx.backend.apply(desired)
                log.info("restored applied configuration revision %s", applied.id)
                return
            except BackendError as exc:
                if time.monotonic() < deadline:
                    log.info("restoring the configuration failed (%s); retrying", exc)
                    time.sleep(retry_interval)
                    continue
                log.error("could not restore applied configuration: %s", exc)
                self.status.last_result = "failed"
                self.status.message = f"Restoring the configuration after start failed: {exc}"
                return

    # -- apply -----------------------------------------------------------------

    def try_begin(self) -> bool:
        """Reserve the apply slot. Returns False if an apply is already running."""
        if not self._lock.acquire(blocking=False):
            return False
        self.status = ApplyStatus(
            phase="validating", last_result=self.status.last_result, started_at=utcnow()
        )
        return True

    def run(self, username: str, client_ip: str) -> ApplyStatus:
        """Perform the apply. Must be preceded by a successful `try_begin()`."""
        try:
            return self._run(username, client_ip)
        except Exception as exc:  # noqa: BLE001 - status must never stay stuck in a busy phase
            log.exception("unexpected error during apply")
            self._finish("failed", f"Unexpected error: {exc}")
            return self.status
        finally:
            self.status.phase = "idle"
            self._lock.release()

    def _finish(self, result: ApplyResult, message: str) -> None:
        self.status.last_result = result
        self.status.message = message
        self.status.finished_at = utcnow()
        self.status.phase = "idle"

    def _run(self, username: str, client_ip: str) -> ApplyStatus:
        backend = self.ctx.backend
        with self.ctx.db.transaction() as db:
            snapshot, desired = self.desired_from_working_copy(db)
            changes = self.changes(db)
            result = validate_state(desired, backend.capabilities(), backend.uplinks())
            self.status.issues = [i.to_dict() for i in result.issues]
            if not result.ok:
                audit.record(
                    db,
                    "config.apply",
                    username=username,
                    result="rejected",
                    client_ip=client_ip,
                    details={"errors": [i.message for i in result.errors]},
                )
                self._finish("validation_failed", "The configuration is invalid and was not applied.")
                return self.status
            rev = ConfigRevision(
                created_by=username, state="pending", snapshot=snapshot, message=f"{len(changes)} change(s)"
            )
            db.add(rev)
            db.flush()
            self.status.revision_id = rev.id
            rev_id = rev.id

        self.status.phase = "applying"
        final_state, result_code, message = "applied", "success", "Configuration applied."
        try:
            backend.apply(desired)
        except BackendError as exc:
            log.warning("apply of revision %s failed: %s", rev_id, exc)
            self.status.phase = "rolling_back"
            try:
                backend.rollback()
                final_state, result_code = "rolled_back", "rolled_back"
                message = f"Applying failed ({exc}). The previous configuration was restored."
            except BackendError as exc2:
                log.error("rollback after failed apply of revision %s failed: %s", rev_id, exc2)
                final_state, result_code = "failed", "rollback_failed"
                message = f"Applying failed ({exc}) and the rollback failed as well ({exc2})."

        with self.ctx.db.transaction() as db:
            rev2 = db.get(ConfigRevision, rev_id)
            if rev2 is None:
                raise RuntimeError(f"revision {rev_id} vanished during apply")
            rev2.state = final_state
            rev2.message = message
            audit.record(
                db,
                "config.apply",
                username=username,
                target=f"revision {rev_id}",
                result="ok" if final_state == "applied" else "failed",
                client_ip=client_ip,
                details={
                    "changes": [{k: c[k] for k in ("kind", "label", "change", "fields")} for c in changes],
                    "message": message,
                },
            )
            self._prune(db)
        self._finish(result_code, message)  # type: ignore[arg-type]
        return self.status

    def _prune(self, db: OrmSession) -> None:
        keep = self.ctx.settings.revisions_keep
        ids = db.scalars(select(ConfigRevision.id).order_by(ConfigRevision.id.desc())).all()
        protected = latest_revision(db)
        old = [i for i in ids[keep:] if protected is None or i != protected.id]
        if old:
            db.execute(delete(ConfigRevision).where(ConfigRevision.id.in_(old)))

    # -- working copy operations -----------------------------------------------

    def discard(self, db: OrmSession) -> bool:
        applied = latest_revision(db)
        if applied is None:
            return False
        load_snapshot_into_working_copy(db, applied.snapshot, self.ctx.secrets)
        return True

    def restore_revision(self, db: OrmSession, revision_id: int) -> bool:
        rev = db.get(ConfigRevision, revision_id)
        if rev is None:
            return False
        load_snapshot_into_working_copy(db, rev.snapshot, self.ctx.secrets)
        return True


def runtime_safe(fn: Any, default: Any) -> Any:
    """Call a backend query; return `default` if the backend is unreachable."""
    try:
        return fn()
    except (BackendError, ApplyError) as exc:
        log.warning("backend query failed: %s", exc)
        return default
