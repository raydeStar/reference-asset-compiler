"""RealESRGAN x4 of a drawing; the drawing's own broad tone is put back.

Uses the graphics card when it can see one (seconds): run it under gpu_reservation.py. Hide the card with
CUDA_VISIBLE_DEVICES= to use the processor (about 5 minutes for 1024 x 1536).

  python sharpen.py <RealESRGAN_x4plus.pth> <in.png> <out.png>
"""
import sys
import types

import cv2
import numpy as np
import torch

try:
    import torchvision.transforms.functional_tensor  # noqa: F401
except ImportError:   # basicsr still asks for the old module name
    import torchvision.transforms.functional as F
    old = types.ModuleType('torchvision.transforms.functional_tensor')
    old.rgb_to_grayscale = F.rgb_to_grayscale
    sys.modules['torchvision.transforms.functional_tensor'] = old
from basicsr.archs.rrdbnet_arch import RRDBNet

torch.set_num_threads(6)
weights, src, out = sys.argv[1:4]
net = RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64, num_block=23, num_grow_ch=32, scale=4)
net.load_state_dict(torch.load(weights, map_location='cpu', weights_only=True)['params_ema'])
dev = 'cuda' if torch.cuda.is_available() else 'cpu'
net.eval().to(dev)
im = cv2.imread(src)
h, w = im.shape[:2]
big, tile, pad = np.zeros((h * 4, w * 4, 3), np.float32), 256, 12
x = im[..., ::-1].astype(np.float32) / 255
with torch.inference_mode():
    for y in range(0, h, tile):
        for c in range(0, w, tile):
            y0, x0, y1, x1 = max(y - pad, 0), max(c - pad, 0), min(y + tile + pad, h), min(c + tile + pad, w)
            r = net(torch.from_numpy(x[y0:y1, x0:x1].copy()).permute(2, 0, 1)[None].to(dev))[0].permute(1, 2, 0).cpu().numpy()
            ye, xe = min(y + tile, h), min(c + tile, w)
            big[y * 4:ye * 4, c * 4:xe * 4] = r[(y - y0) * 4:(ye - y0) * 4, (c - x0) * 4:(xe - x0) * 4]
big = np.clip(big[..., ::-1] * 255, 0, 255)
base, s = cv2.resize(im, (w * 4, h * 4), interpolation=cv2.INTER_CUBIC).astype(np.float32), w * 4 / 120
big += cv2.GaussianBlur(base, (0, 0), s) - cv2.GaussianBlur(big, (0, 0), s)
cv2.imwrite(out, np.clip(big, 0, 255).astype(np.uint8))
