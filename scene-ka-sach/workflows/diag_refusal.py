"""Find which part of the script prompt triggers a model refusal (PROHIBITED_CONTENT) — prints one line per variant."""
from __future__ import annotations
from agents import llm, prompts, factcheck, script_agent
from database import db


def run(topic_id: int | None = None) -> None:
    import os
    os.environ["SSK_NO_FALLBACK"] = "1"  # test each model on its own
    t = (db.one("SELECT * FROM topics WHERE id=?", (topic_id,)) if topic_id else
         db.one("SELECT * FROM topics WHERE hold_reason LIKE 'model refused%' ORDER BY updated_at DESC LIMIT 1"))
    if topic_id is None:
        t = db.one("SELECT * FROM topics WHERE id=32") or t
    if not t:
        print("no refused topic"); return
    claims = factcheck.verified_claims(t["parent_topic_id"] or t["id"])
    ctx = "\n".join(f"{c['claim_key']} [{c['claim_type']}/{c['status']}]: {c['claim']}" for c in claims)
    tw, desc = script_agent.target_words("short")
    def prompt(claims_txt, title=t["title"]):
        return prompts.SCRIPT_PROMPT.format(kind="YouTube SHORT (vertical)", title=title, angle=t["angle"],
                                            target_words=tw, target_desc=desc, structure=prompts.SHORT_STRUCTURE,
                                            extra="", claims=claims_txt, timeline="(see claims)", openings="(none)")
    sys_min = "You write short factual Hinglish video scripts. Return only JSON."
    variants = [("full", prompts.SCRIPT_SYSTEM, prompt(ctx)),
                ("minimal system", sys_min, prompt(ctx)),
                ("no claims", prompts.SCRIPT_SYSTEM, prompt("C1 [fact/confirmed]: (placeholder)")),
                ("neutral title", prompts.SCRIPT_SYSTEM, prompt(ctx, title="Topic"))]
    lines = ctx.splitlines()
    variants = [("full", prompts.SCRIPT_SYSTEM, prompt(ctx))]
    for k in (2, 4, 6, 8, 12, 16):
        if k < len(lines):
            variants.append((f"first {k} claims", prompts.SCRIPT_SYSTEM, prompt("\n".join(lines[:k]))))
    variants.append(("last half claims", prompts.SCRIPT_SYSTEM, prompt("\n".join(lines[len(lines) // 2:]))))
    variants.append(("claims, no keys/tags", prompts.SCRIPT_SYSTEM,
                     prompt("\n".join("- " + l.split(": ", 1)[-1] for l in lines))))
    variants.append(("claims, no ₹", prompts.SCRIPT_SYSTEM, prompt(ctx.replace("₹", "Rs "))))
    raw = [(c['claim_key'], c['claim_type'], c['claim']) for c in claims]
    variants = [("A  'C1: text'", prompts.SCRIPT_SYSTEM, prompt("\n".join(f"{k}: {x}" for k, _, x in raw))),
                ("B  '- C1: text'", prompts.SCRIPT_SYSTEM, prompt("\n".join(f"- {k}: {x}" for k, _, x in raw))),
                ("C  'C1 (verified fact): text'", prompts.SCRIPT_SYSTEM,
                 prompt("\n".join(f"{k} (verified {ty}): {x}" for k, ty, x in raw))),
                ("D  'C1 | fact | text'", prompts.SCRIPT_SYSTEM, prompt("\n".join(f"{k} | {ty} | {x}" for k, ty, x in raw))),
                ("E  tagged, long structure", prompts.SCRIPT_SYSTEM, prompt(ctx).replace(prompts.SHORT_STRUCTURE, prompts.LONG_STRUCTURE)),
                ("F  'C1: text', long", prompts.SCRIPT_SYSTEM,
                 prompt("\n".join(f"{k}: {x}" for k, _, x in raw)).replace(prompts.SHORT_STRUCTURE, prompts.LONG_STRUCTURE))]
    print(f"topic {t['id']}: {t['title']}")
    variants = [v if len(v) == 4 else (*v, None) for v in variants]
    for name, s, p, m in variants[:14]:
        try:
            llm.complete("diag", s, p, want_json=False, max_output_tokens=512, model=m)
            out = "OK"
        except llm.LLMRefused as e:
            out = "REFUSED " + str(e)[:80]
        except Exception as e:
            out = f"ERR {type(e).__name__}: {str(e)[:80]}"
        print(f"  {name:28s} {out}")
