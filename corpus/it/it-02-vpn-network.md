---
id: it-02
title: VPN, Wi-Fi and Remote Access
domain: it
owner: Network Engineering
version: 2.4
status: current
effective: 2026-01-15
audience: all_employees
---
# VPN, Wi-Fi and Remote Access

## 1. When the VPN is needed
The VPN is required for the warehouse management system, the finance system and internal file shares.
Email, Workbench, Slack and Zoom do not need the VPN.
The approved VPN client is GlobalProtect.

## 2. Connecting
Open GlobalProtect, enter the portal address vpn.fernhollow.example and sign in with Okta.
VPN sessions disconnect after 12 hours, or after 60 minutes of inactivity.
The VPN works only on company-managed devices.

## 3. Troubleshooting
If the VPN fails to connect, first confirm that the internet connection works without the VPN.
Next, restart GlobalProtect and check that Okta Verify shows the correct time.
Error 4021 means the device certificate has expired, and the service desk must renew it.
If the problem continues for more than 15 minutes, open a ticket with a screenshot of the error.

## 4. Office Wi-Fi
Company laptops connect automatically to the FH-Corp network.
Personal phones and visitors use the FH-Guest network.
The FH-Guest password changes every Monday and is shown on lobby screens.

## 5. Public Wi-Fi
On public Wi-Fi, connect to the VPN before opening any company system.
A phone hotspot is preferred over public Wi-Fi.
