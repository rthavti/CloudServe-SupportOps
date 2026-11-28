# Simulated stakeholder review of the results

**Status: role-play, not evidence.** These are not interviews with real people. The roles are assumed CloudServe staff at different levels, and the answers
were written by the author with AI assistance to rehearse how each group would react to the evaluation results. They have not been given by anyone and must
not be cited as stakeholder validation. The real interviews are in the supplied `Stakeholder_Interviews.docx` and are the basis of `docs/PRD_v1.md`.
Names below are fictional. Numbers are from run `20261128T164859Z-f9e60e` (80 validation tickets).

**What was shown to each role:** 51 of 80 tickets answered automatically, 29 escalated (36.25%); 15 of the 51 automatic replies disagree with the reference route;
escalation recall 17 of 32; intent 100%; latency about 15 ms; fairness gaps not shown to be under 5 points; human hallucination and satisfaction not measured.

| # | Role (level) | Name (fictional) |
|---|---|---|
| 1 | VP, Customer Support (executive) | Lakshmi Narayana |
| 2 | Support Operations Manager (middle management) | Venkat Rao |
| 3 | Tier-1 Support Agent (front line) | Sravani Devi |
| 4 | Tier-2 Support Engineer (technical escalation) | Harsha Vardhan |
| 5 | Technical Writer, documentation (content owner) | Padmaja Reddy |
| 6 | Compliance and Data Protection Officer (governance) | Anil Kumar Goud |
| 7 | Enterprise customer administrator (external) | Madhavi Latha |

## 1. VP, Customer Support
**Q: Would you switch this on tomorrow?** Not for all tickets. 15 wrong replies out of 51 is too many to send unreviewed to enterprise customers. I would start with the intents where escalation rates in history were already low, such as data export and API usage.
**Q: What do you need to see before a wider rollout?** Human-rated hallucination results and a month of shadow mode, where the system drafts and an agent approves.
**Requirement it implies:** a "draft only" mode per intent and per customer tier. (Not implemented; recorded in PRD v2 as a next step.)

## 2. Support Operations Manager
**Q: Does 36% escalation help your queue?** Yes against the 58% baseline, but the 30% goal is not met, and wrong auto-replies create repeat contacts that cost more than an escalation.
**Q: What would you change?** Show me the reason on every escalation so agents do not re-triage, and give me a weekly report of auto-replies later reopened.
**Requirement:** reopen tracking through the decision log. (Not implemented; needs live outcomes.)

## 3. Tier-1 Support Agent
**Q: Are the escalated tickets usable?** The draft, sources and plain-language reason help. I would still want the customer's tier and region at the top.
**Q: What worries you?** Replies that quote documentation but do not answer the actual question. A citation makes them look authoritative.
**Requirement:** agents can flag a sent reply as unhelpful with one click. (Not implemented.)

## 4. Tier-2 Support Engineer
**Q: Anything you would not automate?** Anything where a customer pasted logs, keys or stack traces, and anything touching rollback or data deletion. The risk-signal rules cover keys and security incidents; I would add rollback and deletion wording.
**Q: Is the reply technically right?** Verbatim excerpts are safe but often too generic for a failing deployment.
**Requirement:** extend risk-signal patterns for destructive actions. (Partly covered by the intent policy; wording patterns are a possible next step.)

## 5. Technical Writer
**Q: What do you learn from this?** The documents that are retrieved most, and the intents with no good passage. Tickets with no draft (12 of 80) show documentation gaps.
**Q: What do you need?** A list of tickets with no retrievable answer, grouped by intent, every week.
**Requirement:** documentation-gap report. (The "tickets without draft" count exists in the metrics; a grouped report does not.)

## 6. Compliance and Data Protection Officer
**Q: Is the audit trail enough?** One row per decision with run, versions, threshold and alternatives is good. Reply text is stored in the database, so access control and retention need a policy.
**Q: Fairness?** I cannot sign off. Fluency shows a 31.7-point gap (p = 0.017, not significant after correction) and the others are above 5 points with small groups. Keep it as an open gate and re-test on a larger set.
**Requirement:** retention rule for stored replies and a fairness gate before production. (Documented as limitations and in the risk register.)

## 7. Enterprise customer administrator
**Q: Would you accept automated replies?** Yes if it is labelled as automated, cites the document, and tells me how to reach a person in one step.
**Q: What would make you lose trust?** A confident wrong answer about billing or security.
**Requirement:** every automatic reply states it is automated and offers a human route. (Check the reply template; the escalation path is implemented.)

## What this role-play is good for
- It turns the evaluation numbers into a list of questions for the real stakeholders: draft-only mode, reopen tracking, agent feedback, destructive-action wording, documentation-gap report, retention.
- It does **not** validate any requirement. Treat each item as a hypothesis to confirm with the real people named in `Stakeholder_Interviews.docx`.
