"""python faces.py <character.json> : scratch/faces.jpg, the finished talking face in the expressions that go wrong first.

Look for: skin through skin at the corners of the mouth, teeth through the lips, an eye that does not close, eyeballs through
the lids or the temple, and a seam round the face."""
import json
import os
import subprocess
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common import Character  # noqa: E402
from rac_env import find_blender  # noqa: E402


def both(**k):
    return {f'{n}_{s}': v for n, v in k.items() for s in 'lr'}


POSES = {'rest': {}, 'smile': both(lip_corner_puller=1), 'jaw open': {'jaw_drop': 1}, 'talking': {'jaw_drop': .35}, 'pucker': both(lip_pucker=1),
         'blink': both(eyes_closed=1), 'half blink': both(eyes_closed=.5), 'laugh': {'jaw_drop': .6, **both(lip_corner_puller=.8, eyes_closed=.3)}}


def main():
    c = Character(sys.argv[1])
    eyes, chin = float(c.metres(c.face[36:48])[:, 1].mean()), c.chin_z
    out = c.f('scratch/faces')
    os.makedirs(out, exist_ok=True)
    poses = {k.replace(' ', '_'): v for k, v in POSES.items()}
    r = subprocess.run([str(find_blender()), '-b', '--factory-startup', '--python-exit-code', '1', '--python',
                        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'render_faces.py'), '--', c.f('face/rig/character-face.glb'),
                        os.path.abspath(out) + '/f', str((eyes + chin) / 2), str(2.3 * (eyes - chin)), json.dumps(poses)],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    print('\n'.join(x for x in r.stdout.splitlines() if x.startswith('POSE')))
    if r.returncode:
        raise SystemExit(r.stdout[-1500:] + r.stderr[-1500:])
    cells = []
    for k in poses:
        pair = [cv2.imread(f'{out}/f-{k}-{v}.png') for v in ('front', 'turned')]
        name = k.replace('_', ' ')
        wide = cv2.getTextSize(name, cv2.FONT_HERSHEY_SIMPLEX, 1, 2)[0][0]
        cv2.rectangle(pair[0], (0, 0), (wide + 24, 48), (28, 22, 20), -1)                        # on a plate: hair may be dark or light
        cv2.putText(pair[0], name, (12, 34), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2, cv2.LINE_AA)
        cells.append(np.vstack(pair))
    cv2.imwrite(c.f('scratch/faces.jpg'), np.vstack([np.hstack(cells[:4]), np.hstack(cells[4:])]), [1, 92])
    print('FACE look at scratch/faces.jpg: every expression on the finished model')


if __name__ == '__main__':
    main()
