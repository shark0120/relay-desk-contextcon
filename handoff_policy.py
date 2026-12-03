"""Ground an English-language escalation in a scoped manual and the customer's own report."""
import re

# Match a reported unsuccessful outcome rather than a generic mention of troubleshooting.
FAILED = re.compile(r"\b(?:still\s+(?:(?:is|was|shows?|comes? out|getting|seeing|looks?)\s+)?(?:empty|blank|stuck|shifted|misaligned|missing|broken|wrong|offline|unchanged|fails?|failing|doesn['’]t|not working|the same|no\s+\w+)|(?:problem|issue|error|symptom)\s+(?:remains|persists)|(?:didn['’]t|did not|doesn['’]t|does not)\s+(?:work|help|fix|resolve)|(?:no|without)\s+(?:change|success|improvement)|(?:it|that|this)\s+failed)\b", re.I)
NEGATED_OR_HYPOTHETICAL = re.compile(r"\b(?:never|not yet|haven['’]t|haven\s+not|have\s+not|hadn['’]t|didn['’]t|did\s+not|not|if|would|could|should|might|will|plan to)\b", re.I)
SOURCE_ATTEMPT = re.compile(r"\b(?:tried|followed|performed|completed|ran|applied|repeated)\s+(?:(?:all|every|the|suggested|documented|procedure|steps?|in|from|of)\s+)*$", re.I)
SUCCESS = re.compile(r"\b(?:worked|was fixed|was resolved|different issue|different device)\b", re.I)
FILLER = {"the","one","to","its","a","then","from","and","of","with","your"}


def reported_failure(text, card):
    normalized = text.lower().replace("’","'")
    # Look only before the unsuccessful outcome. A proposed future action cannot be a past attempt.
    for failure in FAILED.finditer(normalized):
        prior = SUCCESS.split(normalized[:failure.start()])[-1]
        clauses = re.split(r"[.!?;\n]|\bbut\b",prior)
        positive = [c.strip() for c in clauses[-4:] if c.strip() and not NEGATED_OR_HYPOTHETICAL.search(c)]
        source = re.compile(r"(?<!\w)" + re.escape(card["source"].lower()) + r"(?!\w)")
        for clause in positive:
            ref = source.search(clause)
            if ref and SOURCE_ATTEMPT.search(clause[:ref.start()]):
                return True
        # Match the past-tense operation and the named objects for each instruction clause.
        steps = re.split(r",?\s+(?:then|and)\s+",card["answer"].lower().strip("."))
        matches = []
        for step in steps:
            words = re.findall(r"[a-z]+",step)
            if not words:
                break
            verb = words[0]
            past = {"run":"ran","fit":"fitted"}.get(verb,verb + ("d" if verb.endswith("e") else "ed"))
            objects = set(words[1:]) - FILLER
            gerund = verb.removesuffix("e") + "ing"
            matched = False
            for clause in positive:
                forms = [past]
                if re.search(r"\b(?:tried|finished|completed)\b",clause):
                    forms.append(gerund)
                op = re.search(r"\b(?:" + "|".join(forms) + r")\b",clause)
                if op and objects and objects.issubset(re.findall(r"[a-z]+",clause[op.end():])):
                    matched = True
                    break
            matches.append(matched)
        if matches and all(matches):
            return True
    return False


def handoff_basis(ticket, cards):
    applicable = [c for c in cards if (c["device"],c["alert"])==(ticket["device"],ticket["alert"])]
    procedures = {c["answer"].strip().casefold() for c in applicable}
    if len(procedures)>1:
        reason = "ambiguous_manual"
    elif applicable and any(reported_failure(ticket["message"],c) for c in applicable):
        reason = "prior_attempt"
    else:
        return None
    return dict(reason=reason,report=ticket["message"],sources=[
        dict(source=c["source"],procedure=c["answer"]) for c in applicable])
