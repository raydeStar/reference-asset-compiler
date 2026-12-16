// Credits: https://github.com/gokayfem/glsl-studies/blob/main/credit.md#shader-materials-lib-15-leather
// =============================================================================
// 15 · leatherGrain — full-grain vegetable-tanned cowhide: pebbled grain, hair
//      follicle groups, growth/fat wrinkles, and a separately composed tooling
//      layer (swivel cuts, bevels, stamps, creases) with compression + burnish
// =============================================================================
// Real structure. The grain side of a hide is the outer papillary layer of the
// dermis. It is not cracked: it is a continuous skin folded into shallow,
// rounded "pebbles" (≈ .3–1 mm, elongated along the spine where the hide was
// stretched) separated by fine, narrow valleys. Hair follicles are tiny pits
// (≈ 50–150 µm) in small groups (pairs, triplets, short rows), each pit
// inclined along the hair direction: steep wall up-stream where the hair
// entered, shallow ramp down-stream. Growth lines (shallow creases roughly
// across the spine) and, in neck/belly leather, coarser fat wrinkles add a
// sparse larger relief; belly ("loose") grain is coarser than butt/back grain.
// Tooling is a different process applied to dampened leather afterwards: a
// swivel knife cuts a narrow V slit (≈ 1/3 of the thickness); a beveller
// crushes one side of the cut down to a sloped, compressed, burnished face
// so the other side reads raised (a little displaced material pillows up next
// to the wall); stamps press their face into the grain (flat compressed floor,
// rounded shoulders, the stamp's texture); an edge creaser presses a narrow
// round, dark, glossy groove. Where the leather is compressed the grain is
// ironed flat, cells near the boundary are squeezed along it, the surface is
// darker (burnished) and glossier.
//
// Section across a bevelled swivel cut (bevel side = cut distance > 0):
//
//    pillow side          │ bevel side (compressed, burnished, grain flattened)
//   ╭╮╭─╮╭╮ ╭──╮ ╭──╮_    │                     ╭─╮╭──╮╭─╮   ← free grain: pebbles,
//   pebble  pillow    ╲   │   ___________________╱          valleys, follicle pits
//         roll-over ─→ ╲  │  ╱  bevel: depth·(1-d/W)², width W (+ optional matte stipple)
//                      │  │ ╱ ← short wall: (1 − roll)·depth, the rest rolls over
//                       ╲ │╱
//                        ╲╱   swivel cut: exact V wedge, cutDepth, opening 2·cutWidth
//
// Plan of the grain (hair direction → +a):
//     ╭───╮╭────────╮╭──╮
//     │ ∘∘│╰──╮ ∘ ╭─╯│ ∘ │  cells: anisotropic Voronoi with wavy borders, F2−F1 U valleys
//     ╰─╮ ╰───╯╭──╯∘∘╰──╯    (no cracks) whose depth varies along the network, a finer
//       ╰──────╯ ∘ ∘ ∘       shallow sub-network on each pebble; slanted pits in groups of
//          ⌇                 1–3 (rows across the hair, pairs, triangles) pull the valleys to them;
//                            ⌇ growth line (across the hair, sparse, wandering)
//
// Coordinates and units. p is the surface plane position in WORLD units (the
// scene's xz). Heights are WORLD units, positive = up (proud). All grain
// quantities scale with `grainSize` (mean tight-grain cell length across the
// hair, world units, > 0): relief, pore radius, wrinkle spacing etc. are
// fractions of a cell, so the grain is unit-agnostic. `stretch` (≥ 1, draft
// meaning) elongates cells along the hair. Tooling quantities are in WORLD
// units (they belong to the tools, not to the hide).
// Pixel footprint: LeatherSpec.footprint = world size of one (internal) pixel
// at p, e.g. distance(p, camera) / (focal · resolution.y). Pebbles fade over
// 5 → 2 px per cell, pits over 4.5 → 2 px per pore diameter, wrinkles over
// 4 → 1.5 px per crease width; the masks fade to their means (follicle →
// coverage mean, grain → .7) and the lost slope variance is returned as
// `lodRough` (add it to the roughness), so micro detail does not alias at a
// distance. footprint = 0 disables the fade.
//
// API
//   LeatherGrain leatherGrain(vec2 p, float grainSize, float stretch);               // draft call
//   LeatherGrain leatherGrain(vec2 p, float grainSize, float stretch, LeatherSpec s);
//   LeatherGrain leatherGrain(vec2 p, float grainSize, float stretch, LeatherSpec s, LeatherTool t);
//   LeatherSpec leatherSpec();  LeatherToolSpec leatherToolSpec();  LeatherTool leatherToolNone();
//   LeatherTool leatherTool(vec3 cut, vec3 stamp, float stampTex, float crease, LeatherToolSpec ts);
//   LeatherTool leatherTool(vec3 cut, vec3 stamp, float stampTex, float stampWeight, float crease, LeatherToolSpec ts);
//   float leatherSurface(float dBase, LeatherGrain g, float hMax, float arris); // height field → distance
//   float leatherCutV(float dLine, float y, float depth, float halfWidth);   // V groove region SDF
//   float leatherCrease(float dLine, float y, float depth, float radius);    // round groove region SDF
//   vec3  leatherBound(float grainSize, float stretch, LeatherSpec s, LeatherToolSpec ts); // (hMin, hMax, lip)
//   vec3  leatherStampSeeder(vec2 p, vec2 c, float r);  float leatherSeederTex(vec2 p, vec2 c, float r);
//   vec4  leatherStampCamo(vec2 uv, float r);                  // (d, ∇d, ridge tex) in a stamp-local frame
//   float leatherSheen(vec3 n, vec3 v, vec3 l, vec3 t, float rough);  // directional (fibre) sheen lobe
// The grain and the tooling are independent: LeatherSpec never touches the
// tools, LeatherToolSpec never touches the hide; leatherGrain composes them.
//
// Spec (LeatherSpec) — amounts accept exactly 0 (off).              default  range
//   direction      hair / spine direction in p (normalised; 0 → +x)  (1,0)
//   flow           meander of the direction field                    .35     [0, 1]
//   grain          pebble relief amount (×.022 cell)                 1       [0, 2]
//   valley         valley width, fraction of a cell                  .3      [.08, .4]
//   jitter         cell irregularity                                 .8      [0, .85]
//   dome           extra doming of cell tops                         .5      [0, 1]
//   zone           area fraction of loose (belly) grain              .3      [0, 1]
//   zoneScale      zone wavelength, cells                            45      [10, 200]
//   looseScale     loose cell size / tight cell size                 1.7     [1, 2.5]
//   follicle       pit depth amount (×.02 cell)                      1       [0, 2]
//   density        probability that a follicle group exists          .65     [0, 1]
//   groupSize      mean pores per group                              2       [1, 3]
//   poreSize       pore radius, fraction of a cell (±25 % per pore)  .12     [.04, .14]
//   slant          hair inclination (pit asymmetry + elongation)     .7      [0, 1]
//   wrinkle        growth-line depth amount (×.08 cell)              .7      [0, 2]
//   wrinkleSpacing mean cells between growth lines                   16      [6, 60]
//   fat            fat-wrinkle amount (×.09 cell, 3.2× spacing)      0       [0, 2]
//   footprint      world size of a pixel at p, 0 = no LOD fade       0       ≥ 0
//   seed           pattern seed                                      0
//
// Tooling spec (LeatherToolSpec) — WORLD units.                      default  range
//   depth          bevel depth at the swivel cut                     .013    [0, .03]
//   bevelWidth     bevel width W                                     .05     [.01, .1] (clamped to ≥ .005)
//   stampDepth     stamp impression depth                            .008    [0, .016]
//   shoulder       stamp shoulder half-width (rounding)              .006    [.003, .02]
//   pillow         raised displaced material, fraction of the depth  .12     [0, .4]
//   compress       grain flattening at full compression              .88     [0, 1]
//   burnish        burnish (dark, glossy) at full compression        .8      [0, 1]
//   squeeze        grain squeeze along boundaries (warp gain A)      .55     [0, .7]
//   cutDepth       swivel cut depth below the top (for leatherCutV)  .026    [0, .04]
//   cutWidth       cut half-opening at the surface                   .0035   [.001, .01]
//   creaseWidth    radius of the crease mask (burnish/compression)   .007    [.002, .02]
//   texture        stamp-face texture amplitude, fraction of depth   .2      [0, .3]
//   texSlope       max |∇stampTex| the caller supplies (1/world)     450     ≥ 0
//   margin         radius of validity of the local slope bound       .006    [.002, .02] (≥ .001)
//   matte          backgrounder stipple depth on the bevel side      0       [0, .002]
//   matteSize      stipple dot spacing                               .012    [.004, .02] (≥ .002)
//   matteWidth     matted band width from the cut (bevel side)       .06     [.01, .1]
//   roll           pillow-side roll-over at the cut, fraction of depth .75   [0, 1]
//   rollWidth      roll-over width                                   .012    [.004, .02] (≥ .002)
// The tool inputs are supplied by the caller, so any motif works:
//   cut   = (signed distance to swivel-cut curves, ∇) with POSITIVE on the side
//           that is bevelled down; vec3(1e3, 0, 0) = no cut. |∇| ≤ 1 required.
//   stamp = (signed distance to stamp faces, ∇), NEGATIVE inside the impression;
//           ∇ = 0 disables the squeeze for that stamp (use it where the
//           gradient jumps, e.g. between neighbouring seeder dots).
//   stampTex = stamp face texture in [-1, 1] (+ = leather pushed up into a
//           groove of the stamp face), used only on the floor; |∇| ≤ texSlope.
//   stampWeight = 0..1 depth scale of the stamp under p (graded pear shader,
//           rocked tool); |∇| ≤ texture·texSlope.
//   crease = unsigned distance to creaser lines (mask only; carve the groove
//           geometry with leatherCrease). Cuts are carved with leatherCutV.
//
// Result (LeatherGrain)
//   h          surface height on p's side of the cut: grain + wrinkles + tool (world)
//   follicle   0..1 pore mask (LOD-faded to its coverage mean)
//   press      0..1 compression (tool), = draft `press`
//   grain      0..1 cell interior (0 in a valley, 1 on a cell top), = draft `grain`
//   cellId     0..1 grain cell id (dominant lattice)
//   wrinkle    0..1 growth/fat wrinkle mask;   valley  0..1 valley depth mask (dye pooling)
//   burnish    0..1 burnish;   zone  0..1 loose-grain weight
//   tangent / bitangent   hair direction frame in p (unit)
//   lodRough   roughness to add for detail removed by the LOD fade
//   toolH      tool height alone;  hAlt  height on the other side of the cut
//   side       signed cut distance (as supplied);  stampIn  0..1 inside a stamp face
//   lip, margin  local Lipschitz divisor and its radius of validity (leatherSurface)
//
// Numerical bounds. Cell units x = q/(grainSize·(stretch,1)). The valley
// coordinate e = F2 − F1 has |∇e| ≤ 2 (the pore pull 1.2·rim adds ≤ 1.2·stretch);
// the pebble flank smoothstep(0, vw, e) ≤ 1.5/vw; per-cell height (±12.5 %) and
// dome (.4·dome) multiply the flank; the fine network (×2.1 frequency, depth
// .15, valley .8·vw) adds .15·1.5/(.8vw)·2·2.1; the valley-depth noise adds 4.5;
// the border warp (.14·vnoise at 1.3/cell) multiplies all of it by 1.39. A pit
// (1 − r²)² with slant asymmetry has slope ≤ .02·fol·(1.54·(1 + .6·slant) +
// .6·slant/el)/rp (pore size and depth scale together). Wrinkles ≤ .08·wr·1.3/1.2
// + .09·fat·1.3/3. The direction meander multiplies by ≤ 1 + .23·flow. Tools:
// bevel 2·depth/W, pillow .12·depth·1.54/(.4W), roll-over 2·roll·depth/rollW,
// matte 2·matte·(1.54/(.35·matteSize) + 1.5/(.35·matteWidth)) (summed dots ≤ 2),
// stamp shoulder .75·D/sh, stamp pillow, 1.4·texture·D·texSlope; the squeeze warp multiplies grain slopes by
// ≤ 1 + 1.05·squeeze. leatherBound() sums every term (global, conservative);
// leatherGrain() returns g.lip with only the terms whose bands lie within
// `margin` of p (band weights ramp over 3·margin, so g.lip is continuous: a
// jump would bend finite-difference normals into hairline rings) and with the
// LOD weights applied. leatherSurface() returns
//   max(min(CSG((dBase − h)/g.lip), margin), dBase − hMax)
// — a local estimate trusted only within `margin`, floored by the always valid
// far bound. The cut wall is not a height-field slope: the two sides are
// separate height fields intersected with the half spaces cut ≥ 0 / cut ≤ 0
// (exact 2D distance), so the vertical wall costs nothing; its pillow-side top
// arris is rounded with smax(·, arris) (over-estimates by ≤ arris/4). V and
// round grooves are exact convex / disc regions. Recommended STEP_SCALE .9.
// Cells: 3×3 F1/F2 search per lattice (two lattices: main + fine; exact F1,
// F2 exact except rare far corners at jitter .85); the loose lattice is only
// evaluated inside the zone blend band. Follicles: 2×2 lattice search; a
// group's extent incl. jitter is ≤ .5 lattice cell so the search is complete
// (pore spacing is clamped to keep that true for poreSize ≤ .14).
//
// Changes from the draft. Draft: one isotropic Voronoi with wide dark borders
// (read as mud cracks), triplet blobs at 46 % of cells, a hard-coded "press"
// band, no LOD, h = .07·grainSize. Now: anisotropic rounded pebbles with wavy,
// varying-depth U valleys and a fine sub-network, two zones (tight / loose
// lattice), slanted follicle pits in 1–3-pore groups pulled into the valleys,
// growth and (optional) fat wrinkles, a direction field with meander and a
// returned frame, footprint LOD with lodRough, and a separate tooling layer
// (bevelled cuts with a real wall, stamps with rounded shoulders and texture,
// creases; compression flattens grain, squeezes cells along the boundary,
// burnishes, pillows). New: LeatherSpec / LeatherToolSpec / LeatherTool,
// leatherTool, leatherSurface, leatherBound, leatherCutV, leatherCrease, stamp
// helpers, leatherSheen. The draft call keeps its signature and returns the
// new default grain WITHOUT the draft's built-in press band (tooling is a layer
// now, press = 0); `h` is still signed relief in world units (≈ .03·grainSize
// peak to valley), `follicle`, `press`, `grain` keep their meaning.
//
// Known limitations. The direction meander is a domain warp (no hair whorls).
// Cut curves of different shapes must be separated by more than ~2·(1.6·W +
// margin): the caller's signed `cut` field decides the side and the squeeze
// uses its gradient, which jumps on medial axes. The beveller face has no
// checkered texture and leaves no walking marks. Footprint LOD makes the micro
// geometry depend on the camera distance (by design). Fat wrinkles do not fold
// the grain. Stamps are height fields: their walls are limited to the shoulder
// slope (no undercut stamp edges).
// =============================================================================

struct LeatherSpec {
    vec2  direction;
    float flow, grain, valley, jitter, dome, zone, zoneScale, looseScale;
    float follicle, density, groupSize, poreSize, slant;
    float wrinkle, wrinkleSpacing, fat;
    float footprint, seed;
};

LeatherSpec leatherSpec() {
    return LeatherSpec(vec2(1, 0),
                       .35, 1., .3, .8, .5, .3, 45., 1.7,
                       1., .65, 2., .12, .7,
                       .7, 16., 0.,
                       0., 0.);
}

struct LeatherToolSpec {
    float depth, bevelWidth, stampDepth, shoulder, pillow, compress, burnish, squeeze, cutDepth, cutWidth, creaseWidth;
    float texture, texSlope, margin;
    float matte, matteSize, matteWidth, roll, rollWidth;
};

LeatherToolSpec leatherToolSpec() {
    return LeatherToolSpec(.013, .05, .008, .006, .12, .88, .8, .55, .026, .0035, .007,
                           .2, 450., .006,
                           0., .012, .06, .75, .012);
}

// Evaluated tooling at one point (see leatherTool). Heights in world units.
struct LeatherTool {
    float hB, hP;       // tool height on the bevel side / pillow side of the cut
    float cB, cP;       // compression on each side (0..1)
    float side;         // signed cut distance (positive = bevel side)
    vec2  warp;         // grain-space offset (world) from the boundary squeeze
    float burnishGain;  // burnish per unit compression
    float flatten;      // grain flattening per unit compression
    float stampIn;      // 0..1 inside a stamp face
    float lipT;         // local tool slope bound (ball of radius margin)
    float warpL;        // local grain-slope gain of the squeeze warp
    float margin;       // radius of validity of lipT / warpL (world)
    float matteD;       // backgrounder stipple depth at p (bevel side, world)
    float matteSize;    // stipple dot spacing (world)
};

LeatherTool leatherToolNone() {
    return LeatherTool(0., 0., 0., 0., 1e3, vec2(0), 0., 0., 0., 0., 1., 1e3, 0., .012);
}

struct LeatherGrain {
    float h, follicle, press, grain;
    float cellId, wrinkle, valley, burnish, zone;
    vec2  tangent, bitangent;
    float lodRough, toolH, hAlt, side, stampIn;
    float lip, margin;
};

// Relief constants (fractions of a cell): pebble height, pit depth, growth line, fat wrinkle.
const float leather_kPebble = .022, leather_kPit = .02, leather_kWrinkle = .08, leather_kFat = .09;

// ------------------------------------------------------------------ helpers

// Bump with compact support |x| < 1, value 1 at 0, zero slope at both ends.
float leather_bump(float x) { float s = 1. - min(x * x, 1.); return s * s; }

// 1 on [lo − R, hi + R], smooth ramps to 0 at lo − 4R and hi + 4R (R > 0 guarded).
float leather_band(float x, float lo, float hi, float R) {
    float r = max(R, 1e-5);
    return smoothstep(lo - 4. * r, lo - r, x) * (1. - smoothstep(hi + r, hi + 4. * r, x));
}

// Cells: 3×3 search, returns (e = F2 − F1, F1, id) in lattice units.
vec3 leather_cells(vec2 x, float jit, float seed) {
    vec2 n = floor(x), f = fract(x), best = vec2(0);
    float f1 = 8., f2 = 8.;
    for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
        vec2 g = vec2(i, j);
        vec2 r = g + .5 + jit * (hash22(n + g + seed) - .5) - f;
        float d = dot(r, r);
        if (d < f1) { f2 = f1; f1 = d; best = g; } else if (d < f2) f2 = d;
    }
    f1 = sqrt(f1); f2 = sqrt(f2);
    return vec3(f2 - f1, f1, hash12(n + best + seed + 17.3));
}

// Pebbled grain on one lattice. x: lattice coords; pullE: pore-pull bound on
// the valley coordinate (lattice units). Borders are made wavy by a small warp
// (|J − I| ≤ leather_kWarpJ), and every pebble carries a finer, shallower
// secondary crease network (2.1× frequency, depth leather_kFine) — the grain
// of a hide is hierarchical, not a single polygon net. Returns height 0..~1.2.
const float leather_kWarp = .14, leather_kWarpJ = .39, leather_kFine = .15, leather_kFineF = 2.1;
float leather_grainCells(vec2 x, float jit, float vw, float dome, float pullE, float seed, out float interior, out float id) {
    vec2 xw = x + leather_kWarp * (vec2(vnoise(x * 1.3 + seed), vnoise(x * 1.3 + seed + 19.1)) - .5);
    vec3 c = leather_cells(xw, jit, seed);
    c.x = min(c.x, pullE);                                   // a pore pulls a valley to it
    vec3 c2 = leather_cells(xw * leather_kFineF + 7.7, jit, seed + 5.);
    float s = smoothstep(0., vw, c.x), s2 = smoothstep(0., .8 * vw, c2.x);
    // valley depth varies along the network (some creases fade out): m ∈ [.3, 1]
    float m = .3 + .7 * smoothstep(.2, .8, vnoise(xw * 1.7 + seed + 3.3));
    float v = 1. - m * (1. - s);
    interior = v * (1. - .5 * (1. - s2));
    id = c.z;
    return (v + s * (.25 * (c.z - .5) + dome * .4 * (1. - min(c.y, 1.)))) * (1. - leather_kFine * (1. - s2));
}

// One family of wandering creases across the hair. a, b: along / across
// coordinates in cells. Returns (depth profile 0..1, mask 0..1).
vec2 leather_creases(float a, float b, float spacing, float width, float wander, float keep, float seed) {
    float w = a / spacing + wander * (vnoise(vec2(b / (spacing * 2.5), seed)) - .5);
    float k = floor(w + .5), f = w - k;                      // line k at f = 0, |f| ≤ .5
    float s = abs(f) * spacing / width;                      // support s < 1 ⇔ |f| < width/spacing ≤ .5
    float line = step(1. - keep, hash11(k * 1.37 + seed))
               * smoothstep(.3, .7, vnoise(vec2(b / (spacing * 1.7), k * 7.31 + seed)));
    float prof = leather_bump(s) * line;
    return vec2(prof, prof);
}

// Follicle groups. y: follicle-lattice coords (hair along +x), rp: pore radius
// (lattice units). Returns (pit depth 0..~1.9, mask 0..1, distance to the
// nearest pore rim (lattice units, ≥ 0), clamped to the radius the 2×2 search
// guarantees, so it is continuous across search-block switches).
vec3 leather_follicles(vec2 y, float rp, float density, float groupSize, float slant, float seed) {
    float pit = 0., mask = 0., rim = 8.;
    if (density <= 0.) return vec3(0., 0., rim);
    float el = 1. + .5 * slant;                               // elongation along the hair
    // group extent ≤ 1.21·sp (offset + jitter) + 1.2·rp·el ≤ .4 lattice cell
    float sp = clamp(2.4 * rp, 0., (.4 - 1.2 * rp * el) / 1.21);
    float ext = 1.21 * sp + 1.2 * rp * el;
    vec2 c0 = floor(y - .5);
    vec2 bd = min(y - c0, c0 + 2. - y);                       // distance to the searched block's border
    float guard = max(min(bd.x, bd.y) - ext, 0.);             // no unsearched pore is closer than this
    for (int k = 0; k < 4; k++) {
        vec2 cell = c0 + vec2(float(k % 2), float(k / 2));
        vec3 h = hash32(cell + seed * 1.71 + 3.1);
        if (h.z >= density) continue;
        float gw = min((density - h.z) / .06, 1.);           // groups fade in with density (zone varies it in space)
        vec2 h2 = hash22(cell + seed + 41.7);
        float n = clamp(floor(groupSize + (h2.x - .5) * 1.8 + .5), 1., 3.);
        vec2 ctr = cell + h.xy;
        float ang = (h2.y - .5) * .6;
        vec2 ax = vec2(cos(ang), sin(ang)), ay = vec2(-ax.y, ax.x);   // group axis (≈ hair)
        bool row = fract(h.z * 13.7) < .55;                   // short row across the hair, else cluster
        for (int i = 0; i < 3; i++) {
            if (float(i) >= n) break;
            float fi = float(i) - .5 * (n - 1.);
            vec3 hp = hash32(cell * 1.31 + float(i) * 7.13 + seed);
            float a3 = float(i) * 2.0944 + 1.5708 * (n - 2.);
            vec2 o = row ? ay * fi * sp
                         : (n > 2.5 ? (ax * cos(a3) + ay * sin(a3)) * .75 * sp : ay * fi * .9 * sp + ax * fi * .5 * sp);
            o += (hp.xy - .5) * .3 * sp;                      // |jitter| ≤ .15·sp per axis
            float rpi = rp * (.75 + .45 * hp.z);              // size ∝ depth: same slope bound
            vec2 v = y - ctr - o;
            float r = length(vec2(v.x / el, v.y)) / max(rpi, 1e-6);
            rim = min(rim, max(r - 1., 0.) * rpi + (1. - gw) * .2);
            if (r < 1.) {
                float w = leather_bump(r);
                float sa = clamp(v.x / (rpi * el), -1., 1.);
                pit = max(pit, gw * w * (1. - .6 * slant * sa) * rpi / rp);   // steep, deep up-stream (−x)
                mask = max(mask, gw * w);
            }
        }
    }
    return vec3(pit, mask, min(rim, guard));
}

// Backgrounder stipple: round dots (radius .35, depth .6–1) scattered on a
// jittered lattice (jitter .9, 3×3 search, complete for radius .35). Dots are
// summed, not max-ed, so overlaps stay smooth (no creases); the sum is ≤ 2 for
// these radii, which the slope / depth bounds account for. x in dot-lattice units.
float leather_stipple(vec2 x) {
    vec2 n = floor(x);
    float v = 0.;
    for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
        vec2 cell = n + vec2(i, j);
        vec3 h = hash32(cell + 71.3);
        vec2 c = cell + .5 + .9 * (h.xy - .5);
        v += (.6 + .4 * h.z) * leather_bump(length(x - c) / .35);
    }
    return min(v, 2.);
}

// ------------------------------------------------------------------ tooling
// stampWeight ∈ [0, 1] scales the depth (and pillow) of the stamp under p, e.g.
// a graded pear shader or a rocked camouflage tool; its gradient counts as
// stamp texture slope (|∇w| ≤ texSlope·texture). The 5-argument overload uses 1.
LeatherTool leatherTool(vec3 cut, vec3 stamp, float stampTex, float stampWeight, float crease, LeatherToolSpec ts) {
    LeatherTool t = leatherToolNone();
    float W = max(ts.bevelWidth, .005), R = max(ts.margin, .001);
    float d = cut.x;
    // Bevel side: depth·(1 − d/W)², compression follows the depth.
    float sb = clamp(max(d, 0.) / W, 0., 1.);
    float bev = (1. - sb) * (1. - sb);
    // Pillow side: displaced material, bump centred .45·W from the wall (support .05–.85·W),
    // and the cut edge rolls over: drop roll·depth·s², s = 1 − |d|/rollW (convex shoulder,
    // so the wall left between the sides is only (1 − roll)·depth tall and rounded at its top).
    float pil = leather_bump((d + .45 * W) / (.4 * W));
    float rw = max(ts.rollWidth, .002), sr = max(1. - abs(min(d, 0.)) / rw, 0.);
    float roll = clamp(ts.roll, 0., 1.) * ts.depth * sr * sr;
    // Backgrounder matting on the bevel side out to matteWidth (stipple added in leatherGrain).
    float mwid = max(ts.matteWidth, .005);
    float mw = ts.matte > 0. ? 1. - smoothstep(.65 * mwid, mwid, max(d, 0.)) : 0.;
    // Stamps: rounded shoulder, flat compressed floor, face texture inside.
    float sh = max(ts.shoulder, 1e-4), sw = clamp(stampWeight, 0., 1.);
    float inS = 1. - smoothstep(-sh, sh, stamp.x);
    float floorW = 1. - smoothstep(-2. * sh, -sh, stamp.x);
    float stH = -ts.stampDepth * sw * inS * (1. - ts.texture * clamp(stampTex, -1., 1.) * floorW);
    float stP = ts.pillow * ts.stampDepth * sw * leather_bump((stamp.x - sh) / (2.5 * sh));
    float cw = max(ts.creaseWidth, 1e-4);
    float cr = 1. - smoothstep(cw, 2.5 * cw, crease);
    float cmn = max(inS * mix(.5, 1., sw), cr);
    t.hB = -ts.depth * bev + stH + stP;
    t.hP = ts.pillow * ts.depth * pil - roll + stH + stP;
    t.cB = max(max(1. - smoothstep(.5, 1., sb), mw), cmn);  // bevel face (and matted ground) fully compressed
    t.matteD = ts.matte * mw;
    t.matteSize = max(ts.matteSize, .002);
    t.cP = cmn;
    t.side = d;
    // Squeeze: x_grain = p + n·A·d·(1 − (d/1.6W)²)² for d ≥ 0 (bevel side, outside
    // stamps): compresses cells next to the boundary (1 + A), returns to identity
    // by 1.6·W, stays monotonic (slope ≥ 1 − .8·A). Zero gradient ⇒ no squeeze.
    float A = clamp(ts.squeeze, 0., .7);
    float gb = d > 0. ? A * d * leather_bump(d / (1.6 * W)) : 0.;
    float Ws = 3. * sh, ds = stamp.x;
    float gs = ds > 0. ? A * ds * leather_bump(ds / (1.6 * Ws)) : 0.;
    t.warp = cut.yz * gb + stamp.yz * gs;
    t.burnishGain = ts.burnish;
    t.flatten = ts.compress;
    t.stampIn = inS;
    // Local slope of the tool layer, valid in the ball of radius R around p
    // (cut / stamp distances have |∇| ≤ 1, so "within R of a band" is exact).
    // Each band weight is 1 on [lo − R, hi + R] and ramps to 0 over a further 3R,
    // so the divisor is continuous (a jump would bend finite-difference normals).
    float Lt = 2. * ts.depth / W * leather_band(d, 0., W, R)
             + ts.pillow * ts.depth * 1.54 / (.4 * W) * leather_band(d, -.85 * W, -.05 * W, R)
             + 2. * clamp(ts.roll, 0., 1.) * ts.depth / rw * leather_band(d, -rw, 0., R)
             + (ts.matte > 0. ? (2. * ts.matte * 1.54 / (.35 * t.matteSize) + 2. * ts.matte * 1.5 / (.35 * mwid)) * leather_band(d, 0., mwid, R) : 0.)
             + (.75 * ts.stampDepth / sh + ts.pillow * ts.stampDepth * 1.54 / (2.5 * sh) + ts.texture * ts.stampDepth * 1.5 / sh)
               * leather_band(stamp.x, -1.5 * sh, 3.5 * sh, R)
             + 1.4 * ts.texture * ts.stampDepth * max(ts.texSlope, 0.) * leather_band(stamp.x, -1e4, 3.5 * sh, R);   // floor texture + weight gradient
    t.lipT = Lt;
    float wl = max(cut.yz != vec2(0) ? leather_band(d, 0., 1.6 * W, R) : 0.,
                   stamp.yz != vec2(0) ? leather_band(ds, 0., 1.6 * Ws, R) : 0.);
    t.warpL = 1. + A * 1.05 * wl;
    t.margin = R;
    return t;
}

LeatherTool leatherTool(vec3 cut, vec3 stamp, float stampTex, float crease, LeatherToolSpec ts) {
    return leatherTool(cut, stamp, stampTex, 1., crease, ts);
}

// Signed distance region of a swivel-knife V groove (negative inside).
// dLine: unsigned 2D distance to the cut curve; y: height above the top plane.
float leatherCutV(float dLine, float y, float depth, float halfWidth) {
    if (depth <= 0.) return 1e3;
    vec2 n = normalize(vec2(depth, -max(halfWidth, 1e-5)));
    return dot(vec2(abs(dLine), y + depth), n);
}

// Signed distance region of a round groove (creaser / stitch groover):
// disc of `radius` whose bottom is `depth` below the top plane.
float leatherCrease(float dLine, float y, float depth, float radius) {
    if (depth <= 0.) return 1e3;
    return length(vec2(dLine, y - (radius - depth))) - radius;
}

// Slope bound of the grain layer (world height per world distance), with the
// LOD weights of the pebbles / pits / wrinkles (1, 1, 1 = full detail).
float leather_slope(float stretch, LeatherSpec s, float wG, float wF, float wW) {
    float vw = clamp(s.valley, .08, .4);
    float ag = leather_kPebble * max(s.grain, 0.), loose = 1. + .2 * step(1e-4, s.zone);
    float rp = clamp(s.poreSize, .04, .14);
    float an = 1. / min(max(stretch, .5), 1.), de = max(2., 1.2 * max(stretch, .5));
    float dm = clamp(s.dome, 0., 1.), top = 1.125 + .4 * dm;
    // pebble flank + fine network + dome, all × the border warp
    float Lg = ag * loose * an * (1. + leather_kWarpJ)
             * (top * 1.5 / vw * de + top * leather_kFine * 1.5 / (.8 * vw) * 2. * leather_kFineF + .4 * dm + 4.5);   // + valley-depth noise
    float sl = clamp(s.slant, 0., 1.);
    float Lf = leather_kPit * max(s.follicle, 0.) * (1.54 * (1. + .6 * sl) + .6 * sl / (1. + .5 * sl)) / rp;
    float Lw = leather_kWrinkle * max(s.wrinkle, 0.) * 1.3 / 1.2 + leather_kFat * max(s.fat, 0.) * 1.3 / 3.;
    return (Lg * wG + Lf * wF + Lw * wW) * (1. + .23 * clamp(s.flow, 0., 1.));
}

// Conservative height range and GLOBAL Lipschitz divisor of leatherGrain(…, s, t)
// for any tool evaluated with ts: (hMin, hMax, sqrt(1 + L²)). leatherGrain also
// returns a tighter LOCAL divisor (g.lip) valid within g.margin, used by leatherSurface.
vec3 leatherBound(float grainSize, float stretch, LeatherSpec s, LeatherToolSpec ts) {
    float ag = leather_kPebble * max(s.grain, 0.), loose = 1. + .2 * step(1e-4, s.zone);
    float W = max(ts.bevelWidth, .005), sh = max(ts.shoulder, 1e-4);
    float Lt = 2. * ts.depth / W + ts.pillow * ts.depth * 1.54 / (.8 * W)
             + .75 * ts.stampDepth / sh + ts.pillow * ts.stampDepth * 1.54 / (2.5 * sh)
             + ts.texture * ts.stampDepth * (1.5 / sh + 1.4 * max(ts.texSlope, 0.));
    Lt += 2. * clamp(ts.roll, 0., 1.) * ts.depth / max(ts.rollWidth, .002)
        + 2. * ts.matte * (1.54 / (.35 * max(ts.matteSize, .002)) + 1.5 / (.35 * max(ts.matteWidth, .005)));
    float L = leather_slope(stretch, s, 1., 1., 1.) * (1. + 1.05 * clamp(ts.squeeze, 0., .7)) + Lt;
    float hMax = grainSize * ag * loose * 1.55 + ts.pillow * (ts.depth + ts.stampDepth);
    float hMin = -grainSize * (leather_kPit * max(s.follicle, 0.) * 1.95 + leather_kWrinkle * max(s.wrinkle, 0.) + leather_kFat * max(s.fat, 0.))
                 - ts.depth - (1. + ts.texture) * ts.stampDepth - 2. * ts.matte;
    return vec3(hMin, hMax, sqrt(1. + L * L));
}

// ------------------------------------------------------------------ grain
LeatherGrain leatherGrain(vec2 p, float grainSize, float stretch, LeatherSpec s, LeatherTool t) {
    LeatherGrain g;
    float gs = max(grainSize, 1e-5);
    float st = max(stretch, .5);
    float seed = s.seed * 13.17;
    vec2 T0 = dot(s.direction, s.direction) > 1e-12 ? normalize(s.direction) : vec2(1, 0);
    vec2 N0 = vec2(-T0.y, T0.x);

    // Direction field: warp across the hair, frame from the warp gradient.
    vec2 pw = p + t.warp;
    vec2 q0 = vec2(dot(pw, T0), dot(pw, N0)) / gs;          // cells
    float fl = clamp(s.flow, 0., 1.), Lf = 60.;
    vec3 nz = noised(q0 / Lf + seed * .37);
    vec2 a = fl * .12 * nz.yz;                               // ∂(offset)/∂q0
    vec2 q = q0 + vec2(0., fl * .12 * Lf * (nz.x - .5));
    vec2 t0 = normalize(vec2(1. + a.y, -a.x));
    g.tangent = t0.x * T0 + t0.y * N0;
    g.bitangent = vec2(-g.tangent.y, g.tangent.x);

    // LOD weights from the pixel footprint.
    float fp = max(s.footprint, 0.);
    float pxCell = fp > 0. ? gs / fp : 1e6;
    float rp = clamp(s.poreSize, .04, .14);
    float wG = smoothstep(2., 5., pxCell);
    float wF = smoothstep(2., 4.5, 2. * rp * pxCell);
    float wW = smoothstep(1.5, 4., 1.2 * pxCell);

    // Loose-grain zone.
    float zA = clamp(s.zone, 0., 1.);
    float zn = vnoise(q / max(s.zoneScale, 1.) + seed + 5.3);
    float thr = 1. - zA;
    float zm = zA <= 0. ? 0. : (zA >= 1. ? 1. : smoothstep(thr - .06, thr + .06, mix(.12, .88, zn)));
    g.zone = zm;

    // Follicles (pulled into the valleys below).
    float fol = max(s.follicle, 0.);
    vec3 fo = vec3(0., 0., 8.);
    if (fol > 0. && wF > 0.)
        fo = leather_follicles(q, rp, clamp(s.density, 0., 1.) * (1. - .35 * zm), clamp(s.groupSize, 1., 3.), clamp(s.slant, 0., 1.), seed);

    // Cells: tight and/or loose lattice.
    float vw = clamp(s.valley, .08, .4), jit = clamp(s.jitter, 0., .85), dome = clamp(s.dome, 0., 1.);
    vec2 x = q / vec2(st, 1.);
    float peb = 0., interior = 0., cid = 0.;
    float pin = 0.;
    float ag = leather_kPebble * max(s.grain, 0.);
    float pull = (1. - wF) * 2. * vw;                        // pore → valley pull, faded with the pores
    if (zm < 1. && wG > 0. && ag > 0.) {
        float idc;
        float pb = leather_grainCells(x, jit, vw, dome, fo.z * 1.2 + pull, seed, pin, idc);
        peb = (1. - zm) * pb; interior = (1. - zm) * pin; cid = idc;
    }
    if (zm > 0. && wG > 0. && ag > 0.) {
        float ls = clamp(s.looseScale, 1., 2.5), idc;
        float pb = leather_grainCells(x / ls + 37.1, jit, vw * 1.1, dome, (fo.z * 1.2 + pull) / ls, seed + 11., pin, idc);
        peb += zm * 1.2 * pb; interior += zm * pin; if (zm > .5) cid = idc;
    }

    // Wrinkles across the hair.
    float spc = clamp(s.wrinkleSpacing, 6., 60.);
    vec2 wr = leather_creases(q.x, q.y, spc, 1.2, 1.4, .55, seed + 2.);
    vec2 fw = leather_creases(q.x + 7.3 * spc, q.y, spc * 3.2, 3., 2.6, .6, seed + 9.);
    float wrH = leather_kWrinkle * max(s.wrinkle, 0.) * wr.x + leather_kFat * max(s.fat, 0.) * fw.x;
    g.wrinkle = wW * max(wr.y * step(1e-6, s.wrinkle), fw.y * step(1e-6, s.fat));

    // Assemble: amplitudes, LOD, compression.
    float grainH = ag * wG * peb;
    float pitH = leather_kPit * fol * wF * fo.x;
    float lodR = .35 * (1. - wG) * min(s.grain, 1.5) * .5 + .25 * (1. - wF) * min(fol, 1.5) * clamp(s.density, 0., 1.) * .5;
    // Means that replace faded detail in the masks (keeps far albedo consistent).
    float folMean = clamp(s.density, 0., 1.) * clamp(s.groupSize, 1., 3.) * PI * rp * rp * (1. + .5 * clamp(s.slant, 0., 1.)) / 3.;

    float cmpB = clamp(t.cB, 0., 1.), cmpP = clamp(t.cP, 0., 1.);
    float flB = 1. - t.flatten * cmpB, flP = 1. - t.flatten * cmpP;
    float matH = t.matteD > 0. ? t.matteD * leather_stipple(p / t.matteSize) : 0.;
    float hB = -matH + gs * (grainH * flB - pitH * (1. - .8 * t.flatten * cmpB) - wrH * wW * (1. - .5 * t.flatten * cmpB)) + t.hB;
    float hP = gs * (grainH * flP - pitH * (1. - .8 * t.flatten * cmpP) - wrH * wW * (1. - .5 * t.flatten * cmpP)) + t.hP;
    bool bev = t.side >= 0.;
    float cmp = bev ? cmpB : cmpP;

    g.h = bev ? hB : hP;
    g.hAlt = bev ? hP : hB;
    g.toolH = bev ? t.hB : t.hP;
    g.side = t.side;
    g.press = cmp;
    g.burnish = clamp(cmp * t.burnishGain, 0., 1.);
    g.follicle = mix(folMean, fo.y, wF) * (1. - .8 * t.flatten * cmp) * step(1e-6, fol);
    g.grain = mix(1. - .3 * step(1e-6, ag), interior, wG * step(1e-6, ag));
    g.valley = (1. - g.grain) * (1. - t.flatten * cmp);
    g.cellId = cid;
    g.lodRough = lodR * (1. - t.flatten * cmp);
    g.stampIn = t.stampIn;
    float L = leather_slope(st, s, wG, wF, wW) * t.warpL + t.lipT;
    g.lip = sqrt(1. + L * L);
    g.margin = t.margin;
    return g;
}

LeatherGrain leatherGrain(vec2 p, float grainSize, float stretch, LeatherSpec s) {
    return leatherGrain(p, grainSize, stretch, s, leatherToolNone());
}

LeatherGrain leatherGrain(vec2 p, float grainSize, float stretch) {
    return leatherGrain(p, grainSize, stretch, leatherSpec(), leatherToolNone());
}

// Height field → distance with the swivel-cut wall. dBase: distance to the
// undisplaced top (|∇| = 1, positive above); hMax: global upper height bound
// (leatherBound().y); arris: radius-like rounding of the wall's top arris on the
// pillow side (world, 0 = sharp; smax over-estimates by ≤ arris/4, keep ≤ .003).
// Uses the local divisor g.lip, which is valid only within g.margin of p, so the
// estimate is clamped to that radius and then floored by the always-valid
// dBase − hMax. Each side of the swivel cut is its own height field clipped by
// the half space of its side (exact 2D distance), which builds the vertical cut
// wall without a slope.
float leatherSurface(float dBase, LeatherGrain g, float hMax, float arris) {
    float f = (dBase - g.h) / g.lip;
    if (abs(g.side) <= 1e2) {
        float fo = (dBase - g.hAlt) / g.lip;
        float fB = g.side >= 0. ? f : fo, fP = g.side >= 0. ? fo : f;
        float pill = arris > 0. ? smax(fP, g.side, arris) : max(fP, g.side);
        f = min(max(fB, -g.side), pill);
    }
    return max(min(f, g.margin), dBase - hMax);
}

// ------------------------------------------------------------------ stamps
// Seeder: round dimple of radius r at c. Returns (signed distance, ∇).
vec3 leatherStampSeeder(vec2 p, vec2 c, float r) {
    vec2 v = p - c;
    float l = length(v);
    return vec3(l - r, l > 1e-7 ? v / l : vec2(0));
}
// Seeder face texture: the convex stamp face leaves a dome-shaped dimple.
float leatherSeederTex(vec2 p, vec2 c, float r) {
    float s = clamp(length(p - c) / max(r, 1e-6), 0., 1.);
    return 1. - 2. * s * s;
}
// Camouflage stamp in its local frame (uv: +y towards the open side of the
// crescent, r = outer radius). Returns (signed distance, ∇, ridge texture).
vec4 leatherStampCamo(vec2 uv, float r) {
    float l1 = length(uv);
    vec2 c2 = vec2(0., .7 * r);
    float l2 = length(uv - c2);
    float d1 = l1 - r, d2 = 1.15 * r - l2;
    vec2 g1 = l1 > 1e-7 ? uv / l1 : vec2(0), g2 = l2 > 1e-7 ? -(uv - c2) / l2 : vec2(0);
    float d = max(d1, d2);
    vec2 gr = d1 > d2 ? g1 : g2;
    float ang = atan(uv.x, -uv.y + 1e-7);                    // 0 at the crescent's back, no seam inside
    float tc = cos(ang * 7.), tex = tc * (1.5 - .5 * tc * tc);   // crisper fan ridges, |∇| ≤ 10.5/ρ
    return vec4(d, gr, tex);
}

// ------------------------------------------------------------------ sheen
// Directional sheen of the oriented grain/fibre surface: a Kajiya–Kay style
// lobe around the hair tangent t (world, unit), normalised so that the
// peak ≈ 1; rough widens it. Returns a scalar to multiply with light·tint.
float leatherSheen(vec3 n, vec3 v, vec3 l, vec3 t, float rough) {
    vec3 tt = normalize(t - n * dot(t, n) + 1e-6 * n);
    float tl = dot(tt, l), tv = dot(tt, v);
    float c = sqrt(max(1. - tl * tl, 0.)) * sqrt(max(1. - tv * tv, 0.)) - tl * tv;
    float e = mix(60., 6., clamp(rough, 0., 1.));
    return pow(max(c, 0.), e) * max(dot(n, l), 0.);
}
