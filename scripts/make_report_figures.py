"""Regenerate the figures used in the project report from data and report files."""
import csv
import json
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "figures"
OUT.mkdir(parents=True, exist_ok=True)
INK, AMBER, TEAL, GREY, RED = "#14213D", "#F2A33A", "#2A9D8F", "#9AA5B8", "#C0392B"
plt.rcParams.update({"font.size": 11, "axes.spines.top": False, "axes.spines.right": False,
                     "figure.dpi": 150, "font.family": "DejaVu Sans"})


def load(p):
    return json.load(open(ROOT / p, encoding="utf-8"))


def save(fig, name):
    fig.tight_layout()
    fig.savefig(OUT / name, dpi=170)
    plt.close(fig)


dev = load("data/development_tickets.json")
m = load("reports/evaluation/evaluation_metrics.json")
mc = load("reports/evaluation_conservative/evaluation_metrics.json")
tune = load("reports/routing_tuning_dev.json")
res = load("reports/evaluation/evaluation_results.json")["results"]

# 1 architecture
fig, ax = plt.subplots(figsize=(10, 4.2)); ax.axis("off"); ax.set_xlim(0, 10); ax.set_ylim(0, 4.2)
def box(x, y, w, h, t, c=INK, tc="white"):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.04", fc=c, ec="none"))
    ax.text(x + w / 2, y + h / 2, t, ha="center", va="center", color=tc, fontsize=9.5, fontweight="bold")
def arrow(x1, y1, x2, y2):
    ax.annotate("", (x2, y2), (x1, y1), arrowprops=dict(arrowstyle="-|>", color=AMBER, lw=2))
top = [("Ingest\n4 channels", 0.2), ("Strip ground\ntruth", 2.7), ("Classify\nintent+urgency", 5.2), ("Route\nanswer/escalate", 7.7)]
for t, x in top: box(x, 2.8, 2.0, 0.9, t)
for i in range(3): arrow(top[i][1] + 2.0, 3.25, top[i + 1][1], 3.25)
box(5.2, 1.5, 2.0, 0.9, "Retrieve\npassages", GREY, INK); arrow(7.2, 2.2, 7.7, 2.85)
bot = [("Generate\nextractive+cite", 7.7), ("Validate\ninjection/PII/cite", 5.2), ("Audit log\nSQLite per run", 2.7), ("Metrics\nreport", 0.2)]
box(7.7, 1.5, 2.0, 0.9, bot[0][0]); arrow(8.7, 2.8, 8.7, 2.4)
for t, x in bot[1:]: box(x, 0.2, 2.0, 0.9, t, TEAL if "Validate" in t else INK)
arrow(8.7, 1.5, 6.9, 1.1); arrow(5.2, 0.65, 4.7, 0.65); arrow(2.7, 0.65, 2.2, 0.65)
ax.text(5, 4.05, "Fail-closed: any error or doubt escalates; nothing is dropped", ha="center", fontsize=10, color=INK)
save(fig, "fig01_architecture.png")

# 2 intent distribution
c = Counter(t["labels"]["intent"] for t in dev).most_common()
fig, ax = plt.subplots(figsize=(8, 6)); ax.barh([k for k, _ in c][::-1], [v for _, v in c][::-1], color=INK)
ax.set_xlabel("Development tickets (n = 500)"); ax.set_title("Intent mix in development data")
save(fig, "fig02_intent_mix.png")

# 3 channel / urgency / tier / fluency
fig, axs = plt.subplots(1, 4, figsize=(11, 3.2))
for ax, key, ttl in zip(axs, [lambda t: t["channel"], lambda t: t["labels"]["urgency"],
                              lambda t: t["customer_tier"], lambda t: t["language_fluency"]],
                        ["Channel", "Urgency", "Customer tier", "Language fluency"]):
    cc = Counter(key(t) for t in dev)
    ax.bar(list(cc), list(cc.values()), color=[INK, AMBER, TEAL, GREY][:len(cc)]); ax.set_title(ttl, fontsize=10)
    ax.tick_params(axis="x", rotation=30, labelsize=8)
save(fig, "fig03_data_profile.png")

# 4 per-intent escalation rate with threshold
pe = tune["per_intent_escalation_rate"]; items = sorted(pe.items(), key=lambda kv: -kv[1]["escalate_rate"])
fig, ax = plt.subplots(figsize=(9, 5.8))
ax.barh([k for k, _ in items][::-1], [v["escalate_rate"] for _, v in items][::-1],
        color=[RED if v["escalate_rate"] > 1 / 3 else INK for _, v in items][::-1])
ax.axvline(1 / 3, color=AMBER, lw=2, ls="--"); ax.text(0.345, 0.3, "cost-rule threshold 1/(1+2) = 0.33", color="#7a4b00", fontsize=9)
ax.set_xlabel("Development escalate rate per intent"); ax.set_title("Which intents the policy escalates")
save(fig, "fig04_escalation_by_intent.png")

# 5 calibration
cal = tune["calibration_oof"]
fig, ax = plt.subplots(figsize=(6.5, 4))
xs = ["Intent", "Urgency"]; b = [cal["intent"]["ece_before"], cal["urgency"]["ece_before"]]; a = [cal["intent"]["ece_after"], cal["urgency"]["ece_after"]]
ax.bar([0 - .18, 1 - .18], b, .36, label="Before temperature scaling", color=GREY); ax.bar([0 + .18, 1 + .18], a, .36, label="After", color=TEAL)
ax.axhline(0.05, color=AMBER, ls="--"); ax.text(1.35, 0.055, "5-point limit", fontsize=9, ha="right")
ax.set_xticks([0, 1]); ax.set_xticklabels(xs); ax.set_ylabel("Expected calibration error (out-of-fold)"); ax.legend(frameon=False)
save(fig, "fig05_calibration.png")

# 6 confusion
cf = m["routing_detail"]["confusion_expected_vs_predicted"]
mat = [[cf["expected_auto_respond__predicted_auto_respond"], cf["expected_auto_respond__predicted_escalate"]],
       [cf["expected_escalate__predicted_auto_respond"], cf["expected_escalate__predicted_escalate"]]]
fig, ax = plt.subplots(figsize=(5, 4.2)); ax.imshow(mat, cmap="Blues")
for i in range(2):
    for j in range(2): ax.text(j, i, mat[i][j], ha="center", va="center", fontsize=16, color="white" if mat[i][j] > 20 else INK)
ax.set_xticks([0, 1]); ax.set_xticklabels(["Auto-respond", "Escalate"]); ax.set_yticks([0, 1]); ax.set_yticklabels(["Auto-respond", "Escalate"])
ax.set_xlabel("System decision"); ax.set_ylabel("Reference route"); ax.set_title("Routing, 80 validation tickets")
for s in ax.spines.values(): s.set_visible(False)
save(fig, "fig06_routing_confusion.png")

# 7 operating points
def op(mm, rr):
    auto = [x for x in rr if x["predicted_action"] == "auto_respond"]
    return len(auto), sum(x["expected_route"] != "auto_respond" for x in auto), len(rr) - len(auto)
rc = load("reports/evaluation_conservative/evaluation_results.json")["results"]
d, c2 = op(m, res), op(mc, rc)
fig, ax = plt.subplots(figsize=(7, 4)); w = .25; x = [0, 1]
ax.bar([i - w for i in x], [d[0], c2[0]], w, color=INK, label="Auto-sent")
ax.bar(x, [d[1], c2[1]], w, color=RED, label="Auto-sent, disagrees with reference")
ax.bar([i + w for i in x], [d[2], c2[2]], w, color=GREY, label="Escalated")
for i, v in enumerate([d, c2]):
    for k, val in enumerate(v): ax.text(i + (k - 1) * w, val + 0.8, val, ha="center", fontsize=9)
ax.set_xticks(x); ax.set_xticklabels(["Default profile\n(cost ratio 2)", "Conservative profile\n(cost ratio 3)"]); ax.set_ylabel("Tickets (of 80)"); ax.legend(frameon=False, fontsize=9)
save(fig, "fig07_operating_points.png")

# 8 latency
lat = [float(r["processing_time_ms"]) for r in csv.DictReader(open(ROOT / "reports/evaluation/ticket_results.csv", encoding="utf-8-sig")) if r["processing_time_ms"]]
fig, ax = plt.subplots(figsize=(7, 3.6)); ax.hist(lat, bins=20, color=INK)
ax.axvline(sorted(lat)[int(.95 * len(lat)) - 1], color=AMBER, lw=2); ax.set_xlabel("End-to-end processing time per ticket (ms)"); ax.set_ylabel("Tickets")
ax.set_title("Latency (amber line = p95; spec limit is 3,000 ms)")
save(fig, "fig08_latency.png")

# 9 fairness
fa = m["fairness"]
fig, axs = plt.subplots(1, 3, figsize=(11, 3.4), sharey=True)
for ax, key, ttl in zip(axs, ["customer_tier", "language_fluency", "customer_region"], ["Customer tier", "Language fluency", "Region"]):
    g = fa[key]["groups"]; ax.bar(list(g), [v["routing_agreement"] * 100 for v in g.values()], color=TEAL)
    ax.set_title(f"{ttl}\nmax gap {fa[key]['max_routing_agreement_gap']*100:.0f} pts, p = {fa[key]['permutation_p_value']:.3f}", fontsize=9)
    ax.tick_params(axis="x", rotation=30, labelsize=8)
axs[0].set_ylabel("Route agreement (%)")
save(fig, "fig09_fairness.png")

# 10 before/after reply review
fig, ax = plt.subplots(figsize=(6.5, 3.8))
lab = ["Intent/document\nmismatches", "Route agreement\n(%)", "Auto-sent"]; bef = [3, 65.0, 50]; aft = [0, 66.25, 51]
ax.bar([i - .18 for i in range(3)], bef, .36, color=GREY, label="Before review fixes"); ax.bar([i + .18 for i in range(3)], aft, .36, color=INK, label="After")
for i in range(3): ax.text(i - .18, bef[i] + 1, bef[i], ha="center", fontsize=9); ax.text(i + .18, aft[i] + 1, aft[i], ha="center", fontsize=9)
ax.set_xticks(range(3)); ax.set_xticklabels(lab); ax.legend(frameon=False)
save(fig, "fig10_review_fixes.png")

# 11 retrieval top score distribution
tops = [max(s.get("score", 0) for s in r["retrieved_sources"]) for r in res if r.get("retrieved_sources")]
fig, ax = plt.subplots(figsize=(7, 3.6)); ax.hist(tops, bins=20, color=AMBER); ax.set_xlabel("Top passage cosine score"); ax.set_ylabel("Tickets")
ax.set_title("Retrieval confidence is low even when the right document ranks first")
save(fig, "fig11_retrieval_scores.png")
print("figures:", sorted(p.name for p in OUT.glob("*.png")))
