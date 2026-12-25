"""How many triangles a character of a tier may have (profiles/triangle-budgets.json), and what that leaves for each piece. Plain Python."""
import json
from pathlib import Path

PROFILE = Path(__file__).resolve().parents[2] / 'profiles/triangle-budgets.json'


def ceiling(tier='hero'):
    tiers = next(r for r in json.loads(PROFILE.read_text(encoding='utf-8'))['roles'] if r['id'] == 'character')['tiers']
    most = {t['id']: t['range'][1] for t in tiers}
    if tier not in most:
        raise SystemExit(f'"tier": "{tier}" is none of {", ".join(most)}')
    return most[tier]


def shared(ask, fixed, most, least=.4):
    """`ask`: triangles each piece would like. When what must stay as it is (`fixed`: hands, a face that moves, eyes, teeth)
    leaves too few, every piece gives up the same share."""
    share = min(1, (.97 * most - fixed) / sum(ask.values()))
    if share < least:
        raise SystemExit(f'{fixed} triangles must stay as they are; the {most} of this tier leave too few for the rest')
    return {k: int(t * share) for k, t in ask.items()}
