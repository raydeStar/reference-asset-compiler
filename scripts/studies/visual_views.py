"""Render eight shaded views and depth-tested UV hits in the same draw call."""

import numpy as np
from PIL import Image
from surface_atlas import read_image


def render(root, d, b, geometry):
    import moderngl as gl

    p, uv, n, _ = geometry
    ctx = gl.create_standalone_context(require=430)
    prog = ctx.program(
        vertex_shader="""#version 430
    in vec3 pos; in vec2 uv; in float light; out vec2 v; out float l;
    void main(){gl_Position=vec4(pos,1.);v=uv;l=light;}
    """,
        fragment_shader="""#version 430
    uniform sampler2D paint; in vec2 v; in float l;
    layout(location=0) out vec4 c; layout(location=1) out vec2 coord;
    void main(){c=vec4(texture(paint,v).rgb*l,1.); coord=v;}
    """,
    )
    s = 768
    fbo = ctx.framebuffer(
        [ctx.texture((s, s), 4), ctx.texture((s, s), 2, dtype="f4")], ctx.depth_renderbuffer((s, s))
    )
    fbo.use()
    ctx.enable(gl.DEPTH_TEST)
    angles = [
        (30, 24),
        (-38, 10),
        (78, -22),
        (144, 32),
        (-145, -15),
        (-82, 25),
        (0, 74),
        (180, -65),
    ]
    p = p.reshape(-1, 3)[:, [0, 2, 1]] * [1, -1, 1]
    n = n.reshape(-1, 3)[:, [0, 2, 1]] * [1, -1, 1]
    img = read_image(d, b, d["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]).convert(
        "RGB"
    )
    t = ctx.texture(img.size, 3, img.tobytes())
    t.build_mipmaps()
    t.use(0)
    folder = root / "views"
    folder.mkdir(parents=True, exist_ok=True)
    for i, (a, e) in enumerate(np.deg2rad(angles)):
        eye = [np.sin(a) * np.cos(e), np.sin(e), np.cos(a) * np.cos(e)]
        right = [np.cos(a), 0, -np.sin(a)]
        basis = np.array([right, np.cross(eye, right), np.negative(eye)]).T
        v = p @ basis
        v -= 0.5 * (v.max(0) + v.min(0))
        v[:, :2] *= 0.91 / np.abs(v[:, :2]).max()
        v[:, 2] *= 0.9 / np.abs(v[:, 2]).max()
        light = 0.74 + 0.31 * np.clip(n @ basis @ [-0.45, 0.66, -0.6], 0, 1)
        buf = ctx.buffer(np.c_[v, uv.reshape(-1, 2), light].astype("f4"))
        vao = ctx.vertex_array(prog, [(buf, "3f 2f 1f", "pos", "uv", "light")])
        fbo.clear()
        vao.render()
        rgba = np.frombuffer(fbo.read(components=4), np.uint8).reshape(s, s, 4)[::-1].copy()
        xy = np.frombuffer(fbo.read(attachment=1, components=2, dtype="f4"), np.float32).reshape(
            s, s, 2
        )[::-1]
        xy = np.clip(xy * 2048, 0, 2047).astype("uint16")
        bg = rgba[:, :, 3] == 0
        xy[bg] = 65535
        rgba[bg] = [215, 219, 224, 255]
        Image.fromarray(rgba[:, :, :3]).save(folder / f"{i}.png")
        np.save(folder / f"{i}.npy", xy)
        vao.release()
        buf.release()
    t.release()
    ctx.release()
