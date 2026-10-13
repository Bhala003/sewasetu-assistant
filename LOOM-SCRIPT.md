# Loom Outline (target: 2 minutes 40 seconds)

Use the deployed demo with synthetic cases only. Keep applicant mobile, bank,
OTP, and login credentials out of the recording. Do not show seeded applicants.

## 0:00–0:20 — What the project does

“Sewa Setu is the system of record. I added two remote MCP interfaces so a
citizen assistant can guide an application and a separate officer assistant
can review and decide a case. Both use the portal's rules and persistence.”

Show the portal home and the four public URLs in the submission checklist.

## 0:20–1:05 — Citizen flow

Connect the citizen MCP in ChatGPT and show scheme information. Use a clearly
fictional applicant. Ask for missing fields instead of guessing. Generate a
browser upload link, open it, upload a synthetic proof file, then return to
ChatGPT. Show the returned upload status and the masked confirmation summary.
Explicitly confirm and show the application number and pending status.

## 1:05–1:45 — Officer flow and system of record

Connect the officer MCP separately. Find the exact synthetic application just
created, inspect its case summary, then record one decision with a concise
reason. Show the same status and audit entry in the portal. Do not decide a
seeded or real applicant case.

## 1:45–2:20 — MCP boundary and evaluation

“The citizen and officer servers have separate OAuth audiences and roles.
Citizen applications are restricted to Sonari, Rajapara, and Borgaon. Officer
responses mask bank details, and decisions require a reviewed pending case and
a reason. The synthetic SDK evaluation passed 19 checks, including upload
reuse refusal, invalid-age and block cases, role isolation, and portal/MCP
visibility.”

Show the public eval dashboard and a redacted check result.

## 2:20–2:40 — What remains

“The integration suite is synthetic and does not prove Tamil or English
conversation quality, voice read-aloud, or usability with older people. The
portal also checks a document's file type and size, not its authenticity. I
would resolve residency proof and run older-user kiosk sessions before a real
rollout.”
