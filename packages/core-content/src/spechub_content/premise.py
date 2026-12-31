"""Role-independent repeated-failure policy. State is scoped to one approved contract."""
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .requirements import Text


class Recheck(BaseModel):
    model_config = ConfigDict(strict=True, str_strip_whitespace=True, extra="forbid")
    id: Text
    status: Literal["fixed", "open", "excluded", "manual"]
    evidence: Text
    challenge: bool = False


class Investigation(BaseModel):
    model_config = ConfigDict(strict=True, str_strip_whitespace=True, extra="forbid")
    id: Text
    premise: Text
    prediction: Text
    distribution: Text
    observation: Text
    decision: Literal["change_method", "new_cause", "false_positive", "redesign", "manual"]
    basis: Text


def transition(previous, checks, attempts, investigations):
    """Count distinct targeted changes, not review rounds, retries, or other failures.

    Caller supplies stable issue keys and verified change identities. A mandatory
    investigation is consumed only with its original premise and explicit evidence.
    """
    prior = {x["id"]: x for x in previous}
    required = {key for key, x in prior.items() if x.get("pending")}
    if sorted(c.id for c in checks) != sorted(prior):
        raise ValueError("原问题必须逐项复核，不能遗漏、重复或替换编号")
    if sorted(i.id for i in investigations) != sorted(required):
        raise ValueError("必须逐项调查指定的共同前提")
    answers = {i.id: i for i in investigations}
    state = {}
    for c in checks:
        old = prior[c.id]
        answer = answers.get(c.id)
        tried = list(old.get("attempts", []))
        if answer:
            expected = {"false_positive": "excluded", "manual": "manual",
                        "redesign": "manual"}.get(answer.decision, "open")
            if answer.premise != old["premise"] or c.status != expected:
                raise ValueError(f"{c.id} 复核前提或处理方式与调查结论不一致")
            if answer.basis == old.get("suggestion") and c.status == "open":
                raise ValueError("必须给出新整改依据")
            tried = []
        elif c.id in attempts and attempts[c.id] not in tried:
            tried.append(attempts[c.id])
        pending = not answer and (c.challenge or (c.status == "open" and len(tried) >= 2))
        if pending and c.status not in ("open", "manual"):
            raise ValueError("争议未解决前不能关闭问题")
        state[c.id] = dict(attempts=tried, pending=pending)
    return state
