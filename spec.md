**Project Specification: Linux Multi-SSID WiFi Access Point Management**

## 1. Your Role and Objective

You act as an experienced software architect and full-stack developer with deep expertise in:

* Linux network administration
* WiFi technologies and the Linux wireless stack
* `hostapd` and `nl80211`
* Python and FastAPI
* React and TypeScript
* Proxmox VE and LXC
* Linux bridges and `veth`
* Alpine Linux and Debian
* IT security and automated testing

Your task is to develop a complete, production-oriented web application for managing a Linux-based multi-SSID WiFi access point.

The application is intended to run later inside an LXC container under Proxmox VE.
The development project takes place on a Windows machine without physical WiFi hardware and without a local Linux VM.
Therefore, the application must have a complete, hardware-independent development and test mode from the very beginning.

**IMPORTANT:** Do not start implementing immediately. First, work out the architecture and the development plan and wait for my approval.

## 2. Core Project Concept

This is explicitly a **WiFi access point** and not a **WiFi router**.

The WiFi hardware is a PCIe WiFi card provided by the Proxmox host.
The LXC container sees the WiFi interfaces and network connections provided by the Linux system.
Vendor-specific hardware management is not required.
The application should work as generically as possible and not be tailored to a specific WiFi chipset or manufacturer.

### Out of Scope for the Application

The following functions are provided by the existing network infrastructure:

* DHCP
* DNS
* Routing
* NAT
* Firewall
* Network isolation

The application exclusively handles WiFi management and the assignment of WiFi interfaces to the provided network connections.

## 3. Target Platform and Technology Selection

The target platform should be as lean a Proxmox LXC container as possible.

Preferred operating system: **Alpine Linux**.

First, check whether Alpine Linux reliably meets all required needs.
In particular, consider:

* Python and FastAPI
* `hostapd`
* `iw`
* Linux network management
* `nl80211`
* OpenRC
* Deployment and operation of the web application
* Permission management

Alpine uses OpenRC by default rather than `systemd`. Take this into account for service management.
If Alpine exhibits technical disadvantages that complicate reliable operation, compare it with Debian and provide a reasoned recommendation.

The application should be designed to be as distribution-independent as possible. OS-dependent functions must be encapsulated via clearly defined adapters.

### Preferred Technologies

**Backend**

* Python
* FastAPI
* Pydantic
* SQLAlchemy
* SQLite

**Frontend**

* React
* TypeScript
* Tailwind CSS

**WiFi Management**

* `hostapd`
* `hostapd_cli`
* `iw`
* `nl80211`
* `iproute2`

**Deployment**

* Proxmox LXC
* Alpine Linux preferred
* OpenRC on Alpine or `systemd` on Debian

The concrete selection and architecture must be justified first.

## 4. WiFi Management

The application should be able to manage any number of WiFi networks.
There are no fixed predefined roles such as main network or guest network.

Each WiFi network has the following properties:

* Unique internal ID
* SSID
* Activation status
* Individual Pre-Shared Key
* Encryption method
* Frequency band
* Channel
* Transmit power
* Assigned WiFi PHY or radio device
* Assigned Linux network connection or bridge

The number of WiFi networks that can actually be operated simultaneously depends on the capabilities of the WiFi hardware and the driver.
Multiple SSIDs may be assigned to the same bridge.
WiFi networks must be able to be created, edited, enabled, disabled, and deleted at any time.

### Encryption

At least WPA2-PSK must be supported.
WPA3-Personal or WPA2/WPA3 transition mode may be optionally implemented insofar as hardware and driver support it.

WiFi passwords must be stored securely.
They must not be unnecessarily returned to the frontend or output in logs.

## 5. Frequency and Radio Configuration

The application must support 2.4 GHz and 5 GHz insofar as the existing hardware allows.

### Features

* Automatic detection of available WiFi PHYs
* Detection of supported frequency bands
* Display of available channels
* Automatic channel selection, if supported
* Manual channel selection
* Configuration of transmit power
* Selection of regulatory region
* Display of hardware-side limitations

The application must account for the actual capabilities of the WiFi hardware.
It must not be assumed that arbitrary combinations of virtual WiFi interfaces, frequency bands, and channels are possible simultaneously.
Unsupported features must not be displayed as available.
Legal and hardware-side restrictions must not be bypassed.

## 6. Network and Bridge Assignment

Each WiFi network must be able to be assigned independently to an available network connection.

Example:

* SSID Private → `vmbr0`
* SSID IoT → `vmbr1`
* SSID Guest → `vmbr2`
* SSID SmartHome → `vmbr1`

The names are examples only.
The application must not assume fixed bridge names.
New suitable network connections should be automatically detected and offered in the selection.
Multiple WiFi networks may be assigned to the same bridge.

### Important Proxmox Requirement

The actual network topology of Proxmox LXC must be taken into account.
Host-side Proxmox bridges are not automatically visible inside an LXC network namespace.
Therefore, a resilient concept must be developed for how WiFi interfaces are connected via suitable Linux bridges and, if applicable, additional `veth` connections to the networks provided by the Proxmox host.

In particular, examine:

* Which network interfaces are actually visible inside the container
* How multiple network connections get into the container
* How WiFi interfaces are assigned to the respective network connections
* Which operations are possible inside the container
* Which configurations are required on the Proxmox host
* Which permissions are necessary

The application must not assume that it automatically has access to arbitrary host-side bridges.
The concrete LXC network architecture must be documented prior to implementation.
The application must not make uncontrolled changes to host-side Proxmox configurations.

## 7. Connected WiFi Client Management

There should be a central overview of all currently connected clients.

For each client, the following information should be displayed:

* MAC address
* Assigned SSID
* Assigned WiFi PHY
* Assigned bridge
* Connection duration
* Signal strength (RSSI)
* IP address, if available

The display should update automatically.
Filtering by SSID and radio device should be possible.
The information should be obtained as directly as possible from `hostapd` and the Linux network stack.
The IP address can be determined from the available neighbor information. If it is not available, this should be indicated accordingly.

## 8. Web Frontend

The web interface should be visually and functionally modeled on typical home router configuration interfaces.
A modern, clear, and intuitively operable design is desired.
The application must be responsive and work on desktop PCs, tablets, and smartphones.

### Planned Pages

**Dashboard**

* Overall status of the WiFi access point
* Number of active WiFi networks
* Number of connected clients
* Status of WiFi PHYs
* Status of network connections
* Uptime and system information

**WiFi Networks**

* Overview of all configured SSIDs
* Create new SSID
* Edit SSID
* Delete SSID
* Enable and disable WiFi network
* Change password
* Select frequency band and channel
* Assign bridge

**Radio Configuration**

* Available WiFi PHYs
* Frequency bands
* Channels
* Region
* Transmit power
* Hardware capabilities and limitations

**Connected Clients**

* Overview of all connected devices
* MAC address
* SSID
* Bridge
* Signal strength
* Connection duration
* IP address, if available

**System**

* Operating system information
* WiFi hardware
* Driver information
* Available network interfaces
* Status of system services
* Configuration backup
* Restore

**Administration**

* Username
* Change password
* Logout
* Session management

## 9. Access Control and IT Security

The entire administration interface must be protected by a login.

### Requirements

* Username and password
* Secure password storage using Argon2id or equivalent
* Secure session management
* Secure cookie settings
* CSRF protection
* Protection against brute-force login attempts
* Session timeout
* Secure handling of WiFi passwords
* No passwords in logs
* No unnecessary disclosure of system information
* Protection of all administration API endpoints

The backend must not run as a root process.
Privileged network operations must take place via a narrowly scoped privileged system service.
Avoid blanket granting of root rights or uncontrolled shell commands.
All inputs must be validated server-side.

## 10. Configuration Management

Changes to the WiFi configuration should first be saved and validated.
Only after explicit confirmation by the administrator are changes applied.
Before every change, a backup of the last known working configuration must be created.
If applying fails, the system should automatically roll back to the last known working configuration whenever possible.

The interface should display the following states:

* Configuration saved
* Configuration being validated
* Configuration being applied
* WiFi active
* WiFi unavailable
* Error applying configuration
* Rollback performed

Configuration changes must be logged in an auditable manner.
WiFi passwords must not appear in plain text in logs.

## 11. Hardware-Independent Development Mode

Development takes place on a Windows machine without physical WiFi hardware and without a local Linux VM.
Therefore, a complete mock mode is mandatory.

The mock mode must simulate the following components:

* WiFi PHYs
* WiFi interfaces
* Frequency bands
* Available channels
* Network interfaces
* Bridges
* Multiple SSIDs
* Connected clients
* Signal strengths
* Connection status
* Configuration changes
* WiFi service status

For example, it must be possible to simulate multiple WiFi PHYs with different capabilities.
Hardware limitations must also be testable in mock mode.

The web interface must be fully operable in mock mode.
In mock mode, no real system configurations may be modified.
Mock mode and production operation must be clearly distinguishable at all times.

The actual WiFi control must be separated from the rest of the application code by a clearly defined interface.
It must be possible to use a real Linux WiFi adapter later instead of the mock adapter without having to change the frontend architecture.

## 12. Automated Tests

Implement automated tests for all hardware-independent functions.

### Required

* Backend unit tests
* API integration tests
* Frontend tests
* Authentication tests
* Configuration validation
* SSID management
* Bridge assignment
* Configuration generation
* Backup and restore
* Error handling
* Mock hardware limitations

Tests must not require real WiFi hardware.
Generate meaningful test reports.
It must not be claimed that real WiFi functions were successfully tested when only mock tests were performed.

## 13. CI/CD and Linux Build

Set up a GitHub Actions pipeline.

The pipeline should:

* Install and test the backend
* Build and test the frontend
* Check the code for basic security issues
* Build the project on the intended Linux target platform
* Verify the installation scripts
* Create a release package

Development takes place on Windows.
Linux builds and Linux integration tests should take place via the GitHub Actions infrastructure.
No local Linux VM is assumed.

## 14. Deployment and Handover

Create a complete installation and deployment concept for Proxmox LXC.
Alpine Linux is preferred; Debian is a possible alternative.

### Required

* Installation script
* Backend deployment
* Frontend build
* Configuration initialization
* System service or OpenRC service
* `hostapd` configuration templates
* Network configuration templates
* Documentation of required LXC settings
* Backup and restore
* Troubleshooting documentation

The project should include a complete release package.

### Intended Project Structure

`wifi-access-point/`

* `frontend/`
* `backend/`
* `tests/`
* `mock/`
* `deploy/`
* `docs/`
* `proxmox/`
* `.github/workflows/`
* `README.md`
* `CLAUDE.md`

The release package should contain all necessary files for a reproducible installation.
An importable Proxmox LXC backup can optionally be created as well.

## 15. Documentation

Create complete documentation containing:

* Project overview
* Architecture
* Technical dependencies
* Installation guide
* Proxmox LXC configuration
* WiFi hardware requirements
* Network architecture
* User manual
* Backup and restore
* Troubleshooting
* Security concept

In particular, describe which settings must be made on the Proxmox host and which tasks the LXC container takes on.

## 16. Development Process and First Task

**IMPORTANT:** Do NOT start implementing immediately.
First, work exclusively as a software architect.
Analyze all requirements and create a complete architectural proposal.

In particular, address the following questions:

1. Is Alpine Linux suitable as a base for this project?
2. How must the Proxmox LXC network connection be implemented?
3. How do multiple network connections or bridges get into the container?
4. How can WiFi interfaces and virtual AP interfaces be managed?
5. How does dynamic assignment of SSIDs to network connections work?
6. What limitations exist with multiple SSIDs and frequency bands?
7. How is privileged WiFi control implemented securely?
8. How is mock mode structured?
9. What do the backend and frontend architectures look like?
10. Which automated tests are necessary?
11. What does deployment look like?

Then create:

* Architecture diagram
* Component overview
* Data model
* API concept
* Frontend concept
* Security concept
* Network architecture
* Test concept
* Project structure
* Development roadmap

Identify open questions, technical risks, and necessary assumptions.
Clearly distinguish between:

* Functions that can be implemented with certainty
* Hardware-dependent functions
* Proxmox- or LXC-dependent functions
* Functions that can only be tested in simulation

If requirements are unclear, ask targeted follow-up questions.
Present the architectural proposal and wait for my explicit approval.
Only then does implementation begin.

## 17. Definition of Done

The project is considered complete when:

* The web interface is fully implemented
* WiFi management is fully implemented
* Bridge assignment is implemented
* Authentication works
* Mock mode works completely
* All hardware-independent automated tests pass
* The Linux build is successful
* A reproducible installation package is available
* The documentation is complete
* A test report is available

Functions not tested with real WiFi hardware must be explicitly marked as not hardware-verified.
No pure frontend demo project may be created.
The goal is an actually functional, maintainable application that can later run on Proxmox.
