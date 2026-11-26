---
doc_id: IT-SUP-001
title: IT Support Guide - IT TIMS, Passwords, VPN and Devices
owner: IT Infrastructure Services
effective: 2026-02-15
---
# IT Support Guide

IT TIMS (Technology Incident Management System) is the single portal for IT incidents and service requests: https://tims.nimbustech.example. The Service Desk is available 24x7 at extension 4357 or +91 80 4718 4357.

## Ticket categories
Network / VPN, Email / Outlook, Hardware, Software Installation, Password / Account, Access, Other. Choose the closest category; the ticket is routed to the right resolver group automatically. OnboardMate can raise tickets for you after you confirm the details.

## Priorities and resolution targets
| Priority | Meaning | Target resolution |
|---|---|---|
| P1 | Business stopped for many users, or a security incident | 4 hours |
| P2 | You cannot work and there is no workaround | 8 business hours |
| P3 | Degraded service or a workaround exists | 2 business days |
| P4 | Service request or how-to question | 5 business days |
Report suspected phishing or a lost laptop immediately by phone as P1; do not wait for a ticket.

## Passwords and account lockout
- Reset your own password at https://passwordreset.nimbustech.example using Microsoft Authenticator MFA. You do not need a ticket for this.
- Passwords must be at least 14 characters and are changed every 90 days. The last 10 passwords cannot be reused.
- After 5 failed sign-in attempts your account is locked for 30 minutes and then unlocks automatically. If you are locked out and cannot use self-service reset, call the Service Desk; agents verify your identity using your employee ID and a code sent to Microsoft Authenticator.
- Never share your password or MFA codes with anyone, including IT staff.

## VPN
- Use GlobalProtect with the portal vpn.nimbustech.example when working outside the office.
- If VPN times out after the MFA prompt, restart GlobalProtect, check that your system date and time are correct and try a different network. If it still fails, raise a Network / VPN ticket with a screenshot of the error.

## Laptops and assets
- Laptops are encrypted with BitLocker and managed by Intune. Do not uninstall security agents (CrowdStrike, Netskope, Intune).
- Software not in the Company Portal requires a Software Installation request with business justification; licensed software needs manager approval.
- Remote joiners receive laptops by courier and must sign the Asset Acknowledgement in IT TIMS within 2 days of delivery.
- Report physical damage within 24 hours. Laptops are refreshed every 4 years.
