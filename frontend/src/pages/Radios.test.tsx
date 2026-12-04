import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { mockApi, radio, renderWithProviders } from "../test/utils";
import { RadiosPage } from "./Radios";

const REGULATORY = { country: "DE", configured_country: "DE", dfs_region: "", source: "firmware", note: "" };

function channel(number: number, widths: number[]) {
  return { number, freq_mhz: 5000 + 5 * number, max_power_dbm: 22, usable: widths.length > 0, dfs: false,
    reason: widths.length ? "" : "Access point operation not permitted (no-IR).", widths };
}

describe("Radios page", () => {
  it("shows the saved channel width even when the channel list does not offer it", async () => {
    // Seen on the Intel AX210: right after an apply the card reported channel 149 as unusable for a moment,
    // and the form showed 20 MHz although 80 MHz was saved.
    mockApi({
      "GET /radios": [radio({ band: "5g", channel: 149, width: 80 })],
      "GET /system/regulatory": REGULATORY,
      "GET /radios/02%3A00%3A00%3Aaa%3A00%3A00/channels?band=5g": [channel(149, [])],
    });
    renderWithProviders(<RadiosPage />);
    const width = await screen.findByLabelText<HTMLSelectElement>("Channel width");
    expect(width.value).toBe("80");
    expect(await screen.findByRole("option", { name: "80 MHz (currently not offered)" })).toBeInTheDocument();
  });

  it("offers the widths of the selected channel", async () => {
    mockApi({
      "GET /radios": [radio({ band: "5g", channel: 149, width: 80 })],
      "GET /system/regulatory": REGULATORY,
      "GET /radios/02%3A00%3A00%3Aaa%3A00%3A00/channels?band=5g": [channel(149, [20, 40, 80])],
    });
    renderWithProviders(<RadiosPage />);
    expect(await screen.findByRole("option", { name: "40 MHz" })).toBeInTheDocument();
    const width = screen.getByLabelText<HTMLSelectElement>("Channel width");
    expect(width.value).toBe("80");
    expect(screen.queryByText(/currently not offered/)).not.toBeInTheDocument();
  });
});

describe("Radios page, bands the card supports but cannot use for an AP", () => {
  it("lists 6 GHz as not permitted and explains why", async () => {
    const caps = radio().capabilities!;
    mockApi({
      "GET /radios": [radio({
        capabilities: { ...caps, bands: [...caps.bands, { band: "6g", widths: [20], standards: ["ax"], usable_channel_count: 0 }] },
        limitations: ["The radio supports 6 GHz, but access point operation is not permitted on any 6 GHz channel."],
      })],
      "GET /system/regulatory": REGULATORY,
      "GET /radios/02%3A00%3A00%3Aaa%3A00%3A00/channels?band=2g": [],
    });
    renderWithProviders(<RadiosPage />);
    const six = await screen.findByRole<HTMLOptionElement>("option", { name: "6 GHz (AP not permitted)" });
    expect(six.disabled).toBe(true);
    expect(screen.getByText(/are supported by the card, but not for an access point here/)).toBeInTheDocument();
    expect(screen.getByText(/The radio supports 6 GHz/)).toBeInTheDocument();
  });
});
