// Credits: https://github.com/gokayfem/glsl-studies/blob/main/credit.md#shader-sculpt-lib-10-weave
// 10 weave — interlaced warp and weft: plain, twill, satin, basket from one rule.
//
// Process. Warp threads run along +y (one per unit of uv.x), weft threads along +x
// (one per unit of uv.y). At every crossing one of the two lies on top. Real
// looms decide that with a lifting plan; every common structure is the same plan
//
//     warp over  <=>  mod(I + step * J, repeat) < up,   (I, J) = floor((i, j) / group)
//
//   plain   repeat 2, up 1, step 1, group 1      twill n/m  repeat n+m, up n, step +-1
//   satin   repeat 5, up 1 (or 4), step 2        basket 2x2 repeat 2, up 1, step 1, group 2
//
// Geometry. Every thread is one continuous tube. Its centre line has a level at each
// crossing (+ over, - under) and eases between neighbouring crossings with a cubic
// smoothstep, so the over/under transition is spread across the whole gap between
// crossings. At a crossing the two centre lines are exactly one separation apart:
// half thickness + half thickness + `clearance` (times `crimp`), so the under thread
// never pokes through the over thread. Inside a float the pair sinks towards the
// midplane together (`floatSag`), keeping the separation. The section is an ellipse
// (half width w, half thickness t), flattened where threads press together (`press`).
// A height field cannot show the undercut half of a tube, so the ellipse continues
// below its tangent point as a straight flank of slope `flank` (C1). The surface is
// the max over the 3 nearest warps and 3 nearest wefts (and the layer below), each a
// continuous function of uv: wherever two threads meet the result is a valley,
// never a step, and neighbouring cells agree on their shared boundary for every plan.
//
//   warp cut across, weft along:      ___           ___
//                                  __/ o \__ weft __/ o \__
//                         ________/  warp   \______/       \___   <- crimp
//
// Yarn detail (ply grooves, fibres, cane grain) is added to each tube before the max,
// so it never creates a step where the visible thread changes.
//
// v3 changes. v2 drew each thread only inside its own cell, with vertical sides
// (round section cut off at its equator), took the top one per pixel and added detail
// to the winner: the field had cliffs at every thread edge and at every warp/weft
// hand-over (march overshoot, holes, "beads"), and with crimp < 1 the crossing threads
// interpenetrated. Now: continuous tubes with C1 flanks, max over neighbours, crossing
// separation enforced. `crimp` now means: centre-line offset at a crossing in units of
// (half thickness + clearance/2), so 1 = threads just touch (default; physically
// consistent), < 1 the threads are drawn merged. `floatSag` shifts the crossing pair
// as a whole (half of v2's displacement). `warp` and `gap` are now soft masks (they
// blend over a small height difference, so colours do not alias at thread meetings).
// Appended: spec `clearance`, `flank`, `balance`; result `index` (integer column / row
// of the visible thread); function `weaveSlope(spec)` (bound on |grad h|).
//
// Spec (supported extremes):
//   repeat, up, step, group   lifting plan, see above (whole numbers as floats);
//                             repeat, group > 0 required; up = 0 (all weft up) and step = 0 (ribs) are fine
//   width     strand half-width*2 / pitch, > 0 required                      .4..1.1
//   thick     strand thickness / width, > 0 required (yarn ~.6, cane ~.2)    .15..1
//   crimp     crossing offset, 1 = touching (0 = flat, threads merge)        0..1.5
//   floatSag  level kept inside a long float, 1 = no sag                     .4..1
//   press     flattening where threads cross (0 = off)                       0..1
//   kind      0 plied yarn, 1 split-cane strip; blends                       0..1
//   plies     plies per yarn, > 0 required (use plyDepth 0 for no grooves)   1..5
//   twist     helix turns per pitch; sign = twist direction (+Z, -S; 0 = straight)  -3..3
//   plyDepth  depth of the grooves between plies, in half thicknesses (0 = off)  0..1
//   fuzz      fibre / grain relief, in half thicknesses (0 = off)            0...3
//   slub      along-thread thickness swelling (0 = off)                      0..1
//   jitter    per-thread width variation, +- fraction (0 = off)              0...5
//   floor_    height of the layer seen through the gaps, in half thicknesses -3..-.5
//   clearance gap between crossing threads, pitch units (>= 0)               0..1
//   flank     steepest slope of a thread side (> 0 required)                 .8..3
//   balance   crimp interchange: share of the crossing offset taken by the warp
//             (0 = equal; 1 = straight weft, all crimp in the warp: warp-faced denim;
//             -1 = straight warp)                                            -1..1
//
// Result:
//   h      height in pitch units (yarn tops ~ crimp*(t + clearance/2)*(1+|balance|) + t .. floor_*t)
//   id     per-thread random 0..1      warp  1 warp, 0 weft, 0 in a gap (soft over ~.3 t
//                                      of height difference, so colours do not alias)
//   along  coordinate along the thread (pitch units)   across  -1..1 over the width
//   twist  ply phase (integer = ply boundary)          occ  0..1 crossing shadow
//   gap    1 where the layer below shows (soft)        index  thread column / row
//
// Marching: |grad h| <= weaveSlope(spec) (pitch units); for a world height
// AMP * h(p.xz / PITCH) return (y - AMP*h) / sqrt(1 + (AMP/PITCH * slope)^2)
// at STEP_SCALE ~.8. Defaults give slope ~1.9.
// Cost: 12 crossing evaluations (5 lifting rules each, mod only), 6 tubes (1 hash,
// 1 vnoise each) and yarn detail (1 asin, 1 vnoise) only for tubes that can be on top.
//
// Fibre revision (curve pass, lib 00_fibre). Appended functions, nothing existing changed:
//   weaveHelix(w, spec)            surface fibre direction of the visible yarn (twist helix,
//                                  thread frame) for directional sheen and fibre roots
//   weaveThread(uv, index, isWarp, spec)   height of ONE given thread's surface (also where
//                                  it is hidden), so fibres laid on a yarn dive with it
// The denim scene (scenes/10_weave.glsl) uses them for
//   * a cotton fibre sheen on the support: fibreLobes around the helix tangent of the
//     visible yarn system (warp / weft), broad (beta ~.34), R uncoloured, TRT through the
//     dye, modulated by the streak value of the fibres it lies on; added to the harness
//     Lambert term, which stands for the multiple-scattered part (STUDY_OPTICS);
//   * fibre kinds 0 body fuzz (roots on the yarn surface, more on the weft), 1 hem fuzz
//     (rolled edge, denser, longer), 2 loops (both ends in the yarn), 3 long curly strays,
//     4 surface fibres lying on the yarn along the helix (near / macro views only: they
//     exist where a yarn spans > ~60 px, in a window round the camera target, keyed by
//     absolute cell). Lengths are Pareto distributed (most a fraction of the yarn
//     diameter). Every loose fibre is kept above the displaced cloth and the table by
//     re-evaluating weave() at each vertex (its buried root excepted).
// Approximations: the helix uses the unpressed half width / thickness (press, slub and
// crimp slope are ignored for the direction; the scene projects it onto the shading
// normal); fibres are lit analytically (fibreLobes + fibreDiffuse, softShadow,
// fibreOpacity), not path traced. Fallback (FIBRE_PASS 0): the same support, relief
// (`fuzz`) and sheen, no loose or surface fibres.

struct WeaveSpec {
    float repeat, up, step, group;
    float width, thick, crimp, floatSag, press;
    float kind, plies, twist, plyDepth, fuzz, slub, jitter;
    float floor_;
    float clearance, flank, balance;
};

WeaveSpec weaveSpec() {                                   // 2/2 twill in 2-ply yarn
    WeaveSpec s;
    s.repeat = 4.; s.up = 2.; s.step = 1.; s.group = 1.;
    s.width = .86; s.thick = .55; s.crimp = 1.; s.floatSag = .8; s.press = .2;
    s.kind = 0.; s.plies = 2.; s.twist = 1.4; s.plyDepth = .2; s.fuzz = .05; s.slub = .15; s.jitter = .06;
    s.floor_ = -1.5;
    s.clearance = .02; s.flank = 1.6; s.balance = 0.;
    return s;
}

struct Weave { float h, id, warp, along, across, twist, occ, gap, index; };

// +1 where the warp of column i lies over the weft of row j, -1 under.
float weave_lift(float i, float j, WeaveSpec s) {
    vec2 g = floor(vec2(i, j) / s.group);
    return mod(g.x + s.step * g.y, s.repeat) < s.up ? 1. : -1.;
}

// Centre-line levels (warp, weft) at crossing (i, j) in units of the half separation.
// Over minus under is always exactly 2; a thread floating past the crossing sags,
// which moves the whole pair towards (over float) or away from (under float) the back.
vec2 weave_levels(float i, float j, WeaveSpec s) {
    float L = weave_lift(i, j, s);
    float sw = weave_lift(i, j - 1., s) == L && weave_lift(i, j + 1., s) == L ? s.floatSag : 1.;
    float sf = weave_lift(i - 1., j, s) == L && weave_lift(i + 1., j, s) == L ? s.floatSag : 1.;
    float mid = .5 * L * (sw - sf);
    return vec2(mid + L * (1. + s.balance), mid - L * (1. - s.balance));
}

// Static shape of one thread at this point: x = across offset from its axis, along =
// coordinate along it, f = fraction between crossings z0 and z1 (levels, units of hs).
// Returns (base height, across u = x / w, centre level in units of hs, half thickness).
vec4 weave_tube(float x, float along, float f, float z0, float z1, float rnd, float hs, WeaveSpec s) {
    float e = f * f * (3. - 2. * f);
    float c = .5 + .5 * cos(TAU * f);                      // 1 on a crossing, 0 half way
    float swell = max(1. + s.slub * (2. * vnoise(vec2(along * .45, rnd * 91.)) - 1.), .2);
    // Half width capped so a thread never reaches past its neighbour's axis: only the
    // 3 nearest threads of each family are evaluated, so a wider one would be clipped.
    float w0 = min(.5 * s.width * (1. + s.jitter * (2. * rnd - 1.)) * swell, .56);
    float w = min(w0 * (1. + s.press * c), .62), t = s.thick * w0 / (1. + s.press * c);
    float z = mix(z0, z1, e);
    float u = x / w, au = abs(u);
    // ellipse cap, then its tangent line of slope `flank` (k in units of t per unit u)
    float k = s.flank * w / t, u0 = k * inversesqrt(1. + k * k);
    float round_ = au < u0 ? sqrt(1. - au * au) : sqrt(1. - u0 * u0) - k * (au - u0);
    float strip = min(1. - pow(min(au, 1.), 8.), k * (1. - au));
    return vec4(z * hs + t * mix(round_, strip, s.kind), u, z, t);
}

// Yarn surface relief on a tube, in units of its half thickness (<= fuzz, >= -plyDepth).
// Multiplied by (1 - u^2) so it fades out (with finite slope) towards the flanks.
// Returns (relief, ply phase).
vec2 weave_detail(float u, float along, float id, WeaveSpec s) {
    float theta = asin(clamp(u, -1., 1.));                 // angle around the yarn axis
    float tw = s.plies * (theta / PI + along * s.twist);
    float g = abs(sin(PI * tw));
    float ply = 1. - (1. - g) * (1. - g);                  // rounded plies, V grooves between
    float fibre = vnoise(vec2(tw * 5. + id * 40., along * 1.5));
    float grain = vnoise(vec2(u * 9. + id * 40., along * .7));
    float r = mix(s.plyDepth * (ply - 1.) + s.fuzz * fibre, s.fuzz * grain, s.kind);
    return vec2(r * max(1. - u * u, 0.), tw);
}

// Bound on |grad h| (pitch units) for this spec: flank slope across, crimp path,
// press / slub width changes and yarn detail along. Measured with
// tests/10_weave__slope.glsl (true max / bound, scene denim spec): defaults 2.2 / 3.1,
// press 1 3.4 / 5.8, plyDepth 1 + twist 3 5.7 / 9.1, crimp 1.5 + sag .4 + balance 1
// 3.1 / 4.3, everything high 6.7 / 15.2.
float weaveSlope(WeaveSpec s) {
    float w0 = min(.5 * s.width * (1. + s.jitter) * (1. + s.slub), .56);
    float T0 = s.thick * w0;
    float hs = s.crimp * (.5 * s.thick * s.width + .5 * s.clearance);
    float along = 1.5 * hs * (3. - s.floatSag + 2. * abs(s.balance))
                + (T0 + s.flank * w0) * (PI * s.press + 1.8 * s.slub)
                + T0 * (2. * PI * s.plies * abs(s.twist) * s.plyDepth + s.fuzz * (8. * s.plies * abs(s.twist) + 3.));
    float across = s.flank + s.thick * (2. * s.plies * s.plyDepth + 3. * s.fuzz * (1. + s.plies) + 2. * s.plyDepth);
    return sqrt(across * across + along * along);
}

Weave weave(vec2 uv, WeaveSpec s) {
    float T0 = .5 * s.thick * s.width;
    float hs = s.crimp * (T0 + .5 * s.clearance);          // centre-line offset at a crossing
    vec2 cell = floor(uv);
    vec2 kc = floor(uv - .5), fc = uv - .5 - kc;           // crossings sit at cell centres
    float floorH = s.floor_ * T0;

    // ---- base tubes: 3 warps (columns cell.x-1..+1), 3 wefts (rows cell.y-1..+1)
    // hMax = the height the highest tube keeps whatever its relief (relief >= -lo*t)
    float lo = mix(s.plyDepth, 0., s.kind), hi = s.fuzz;
    vec4 tb[6]; float rn[6];
    float hMax = floorH;
    for (int n = 0; n < 3; n++) {
        float i = cell.x + float(n - 1), j = cell.y + float(n - 1);
        float ra = hash12(vec2(i, 7.13)), rb = hash12(vec2(13.7, j));
        vec2 a0 = weave_levels(i, kc.y, s), a1 = weave_levels(i, kc.y + 1., s);
        vec2 b0 = weave_levels(kc.x, j, s), b1 = weave_levels(kc.x + 1., j, s);
        tb[n] = weave_tube(uv.x - i - .5, uv.y, fc.y, a0.x, a1.x, ra, hs, s);
        tb[n + 3] = weave_tube(uv.y - j - .5, uv.x, fc.x, b0.y, b1.y, rb, hs, s);
        rn[n] = ra; rn[n + 3] = rb;
        hMax = max(hMax, max(tb[n].x - lo * tb[n].w, tb[n + 3].x - lo * tb[n + 3].w));
    }

    // ---- yarn detail on every tube that can still win (exact: a skipped tube is below
    // hMax even with its highest relief), then the max. Masks use the base heights of
    // all tubes (order statistics of continuous functions: continuous).
    float h1 = floorH, h2 = floorH, hb = floorH, hWarp = floorH - 1., hWeft = floorH - 1.;
    int top = -1; float twTop = 0.;
    for (int n = 0; n < 6; n++) {
        vec4 t = tb[n];
        if (n < 3) hWarp = max(hWarp, t.x); else hWeft = max(hWeft, t.x);
        if (t.x > hb) { h2 = hb; hb = t.x; } else h2 = max(h2, t.x);
        if (t.x + hi * t.w < hMax) continue;
        float along = n < 3 ? uv.y : uv.x;
        vec2 d = weave_detail(t.y, along, rn[n], s);
        float hh = t.x + t.w * d.x;
        if (hh > h1) { h1 = hh; top = n; twTop = d.y; }
    }

    Weave o;
    o.h = h1;
    o.gap = top < 0 ? 1. : 1. - sat((h1 - floorH) / (.3 * T0));
    o.warp = (1. - o.gap) * sat(.5 + (hWarp - hWeft) / (.6 * T0));
    if (top < 0) {
        o.id = 0.; o.along = 0.; o.across = 0.; o.twist = 0.; o.occ = 1.; o.index = 0.;
        return o;
    }
    vec4 t = tb[0]; float idx = cell.x - 1.;
    for (int n = 1; n < 6; n++) if (n == top) { t = tb[n]; idx = n < 3 ? cell.x + float(n - 1) : cell.y + float(n - 4); }
    bool isWarp = top < 3;
    o.id = rn[top];
    o.index = idx;
    o.along = isWarp ? uv.y : uv.x;
    o.across = clamp(t.y, -1., 1.);
    o.twist = twTop;
    // Crossing shadow: the thread dives under its neighbours, and the valley where
    // another thread meets it (continuous: 1 on the valley line from both sides).
    float dive = sat(.5 - .5 * t.z);
    float tuck = 1. - sat((hb - h2) / (.6 * T0));
    o.occ = max(dive * dive, tuck);
    return o;
}

// Surface fibre direction of the visible yarn at this point, in the thread's own frame
// (x along the thread, y across it in the direction `across` grows, z up out of the
// cloth), pitch units, not normalised. Fibres of a spun yarn lie on the twist helix:
// on a line of constant ply phase (weave_detail: tw = plies (asin(u) / PI + along twist))
// the angle round the yarn changes by -PI twist per pitch along it, so the surface point
// moves across by w cos(theta) and down by t sin(theta) times that. w and t are the
// unpressed half width / half thickness of the spec (press and slub ignored). A straight
// yarn (twist 0) gives (1, 0, 0). Crimp and relief are not included: project the result
// onto the shading normal's tangent plane in world space.
vec3 weaveHelix(Weave w, WeaveSpec s) {
    float hw = .5 * s.width, ht = s.thick * hw;
    float u = clamp(w.across, -.999, .999), c = sqrt(1. - u * u);
    float k = -PI * s.twist;
    return vec3(1., hw * c * k, -ht * u * k);
}

// Surface of ONE given thread at uv, whether or not it is the visible one: column `index`
// of the warp (isWarp 1) or row `index` of the weft (isWarp 0). Same tube and yarn detail as
// weave() uses for it. Returns (height in pitch units, across u = offset / half width:
// |u| <= 1 on the yarn, beyond it the C1 flank). A thread that dives under a crossing one
// is simply lower there than weave().h, so something laid on this surface (fibres of the
// curve pass) is hidden by the crossing thread where the yarn really is hidden.
vec2 weaveThread(vec2 uv, float index, float isWarp, WeaveSpec s) {
    float T0 = .5 * s.thick * s.width;
    float hs = s.crimp * (T0 + .5 * s.clearance);
    vec2 kc = floor(uv - .5), fc = uv - .5 - kc;
    vec4 t; float rn, along;
    if (isWarp > .5) {
        rn = hash12(vec2(index, 7.13));
        vec2 a0 = weave_levels(index, kc.y, s), a1 = weave_levels(index, kc.y + 1., s);
        t = weave_tube(uv.x - index - .5, uv.y, fc.y, a0.x, a1.x, rn, hs, s);
        along = uv.y;
    } else {
        rn = hash12(vec2(13.7, index));
        vec2 b0 = weave_levels(kc.x, index, s), b1 = weave_levels(kc.x + 1., index, s);
        t = weave_tube(uv.y - index - .5, uv.x, fc.x, b0.y, b1.y, rn, hs, s);
        along = uv.x;
    }
    vec2 d = weave_detail(t.y, along, rn, s);
    return vec2(t.x + t.w * d.x, t.y);
}
