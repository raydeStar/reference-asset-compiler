// Credits: https://github.com/gokayfem/glsl-studies/blob/main/credit.md#shader-materials-lib-07-endgrain
// =============================================================================
// 07 · woodEndgrain — ring-porous hardwood (oak) as a 3D anatomy volume
// =============================================================================
// Real structure. A stem grows by adding one sheath of wood per year around a pith axis. In a
// ring-porous hardwood (oak, ash, elm) each year starts with EARLYWOOD: 1-3 rows of very large
// vessels (0.2-0.4 mm) formed in spring, in a band whose width barely depends on how fast the
// tree grew; then LATEWOOD: dense fibre tissue with only small vessels, which in oak sit in
// oblique / dendritic radial groups ("flames"), crossed by thin tangential parenchyma lines. The
// last latewood cells are the densest, and the next spring's open pores follow abruptly: the
// ring boundary is sharp on one side and gradual on the other. Good years make wide rings (wider
// latewood), poor years narrow ones; the rings are off-centre (reaction wood), slightly lobed,
// and the pith axis is tilted / bent relative to any sawn face. MEDULLARY RAYS are radial sheets
// of parenchyma: in oak, many tiny uniseriate rays plus broad multiseriate rays (0.2-0.5 mm wide,
// 1-5 cm tall along the grain) that start at some ring and run outward. Vessels are tubes along
// the grain (cut across -> pores, cut lengthwise -> grooves); heartwood vessels are often
// plugged by TYLOSES. Because all of this is a volume, one function must give every face:
//
//   end grain (cut ⊥ axis)         quartersawn (face ∋ radius)      flatsawn (face ⊥ radius)
//   ring arcs; pore rows ●●●       straight ring stripes,           nested arches (cathedrals)
//   at each ring start; rays       open vessel grooves; broad       where the face cuts rings at
//   = light radial lines           rays = large lens "silver        a slant; rays = short dark
//                                  grain" flecks                    lens dashes
//
//   one ring (radial section, pith on the left):
//      ring start                                   ring boundary
//      |  ○ ○ ○  earlywood | transition |  latewood  · ·:· flame  ▓|○ ○ ○ (next year)
//      |   ○ ○ ○  ew(θ)    |    tr      |   ─ ─ parenchyma lines  ▓|
//      density .25 ............ .78 ........................ .98 ▓ -> .25 (abrupt, filtered)
//
// Coordinates and UNITS. Wood coordinates: z = along the stem (grain), the pith axis passes
// through (0,0,0) and leans by axisTilt·z + axisBend·sin(...); world units throughout (defaults
// assume 1 unit = 10 cm, so .03 = 3 mm ring, .0016 = 0.16 mm vessel radius). A caller maps its
// world point into wood coordinates (translate/rotate) and passes the pixel footprint px (world
// units per pixel at p, e.g. distance / (focal · image height)); px drives every filter.
//
// Model.
//   ring coordinate  q = p.xy − axis(z), r = |q|, dir = q/r (no atan in any shape term).
//                    rEff = r·g + noise, g = 1 + eccentric·(dir·e) + 2·wobble·n(dir, z): the
//                    lobing is a function of DIRECTION, so successive rings share their shape.
//                    t = rEff/ringPitch; S(t) = t + v·(.9 n1(t) + 1.6 n1(.19 t)) (per-year +
//                    climate width variation, monotone: S' >= 1 − 1.2·ringVar); ring k = ⌊S⌋,
//                    phase f = fract S, local ring width W = pitch/(S'·g), ρ = f·W (world).
//   earlywood        ew = earlyWidth·(.6..1.4) (noise along the ring, new per year), ≤ .55 W.
//                    early = 1 − smoothstep(ew, ew + transition, ρ). Density .25 → .78, +.2 in the
//                    last 45 % of the latewood, abrupt drop at the boundary blurred over
//                    max(1.4 px, .0004) (both sides meet at the same value: no seam).
//   vessels          rows j = 0..2 at ρ = (j+.5)·2.3 rv, staggered, ne = ⌊2π r_k / 2.45 rv⌋
//                    cells per ring (integer ⇒ the atan wrap is seamless: cell ids hashed mod ne).
//                    Rows exist while (j·rowSp < ew) (smaller in a partial row). Each tube wanders
//                    in ρ and τ along z (λ ≈ 18-35 cm) so side-grain grooves have ends. Oval lumen,
//                    light cell-wall rim, tylose-filled with probability tyloses·heart. Latewood:
//                    flame field (oblique bands with dendritic wiggle, narrowing outward) gates a
//                    finer lattice of small vessels. Vessels never cross a ring boundary (centres
//                    kept ≥ 1.3·radius inside) so a ring-index switch never cuts a pore.
//   rays             two populations (uniseriate, broad), each a hierarchy of angular lattices
//                    n_m = 8·2^m that switch on at r_m = spacing·n_m/2π (odd indices only; 20 % of
//                    broad sites empty), so the spacing stays ~constant from pith to bark and each
//                    ray starts at its own ring and continues outward. Along z each ray is a stack
//                    of lens-shaped sheets (width ∝ sqrt(1 − ζ²), zero at the cell walls ⇒ no seam);
//                    the stack phase drifts with r so rays are also radially interrupted (broad
//                    rays only weakly: they cross many rings). Broad rays have soft edges (pale
//                    ribbons on end grain, satin lens flecks on quartersawn faces). Rays wander
//                    tangentially and uniseriate rays are pushed around the nearest large vessel
//                    (rayDeflect). Broad rays are evaluated first: growth rings DIP toward the
//                    pith where they cross one (rEff += rayDip·pitch·dipWeight; the weight is
//                    smooth: window wd = min(2.5·broadWidth, .9·broadSpacing) across, cosine over
//                    the z cell, start ramp).
//   filtering        lines are box-filtered by exact 1D overlap (woodEndgrain_cover), pores by a
//                    radial ramp of width 2a; when the pixel exceeds ~the pore radius the pore mask
//                    fades to its zone's mean coverage (earlywood .51·density, latewood
//                    .22·flame·density) and pits flatten; rings below the pixel -> mean density.
//   relief           height = proud·densityNorm − poreDepth·max(pitEarly, .6 pitLate), pit depth
//                    ∝ vessel radius (so the pit wall slope is the same for every size).
//   tone / lumen     end grain: light earlywood ramping to darker dense latewood (tone, filtered
//                    like the density); lumen dark brown, darkest at its centre (vesselDepth).
//   sheen            woodEndgrainSheen: Kajiya-Kay lobe around the radial direction (ray cells run
//                    radially), weighted by broad-ray mask × (n·tangent)², for STUDY_OPTICS.
//
// API.
//   WoodEndgrainSpec woodEndgrainSpec();                          defaults below
//   Endgrain woodEndgrainVolume(vec3 p, float px, WoodEndgrainSpec s);   full 3D evaluation
//   float    woodEndgrainHeight(vec3 p, float px, WoodEndgrainSpec s);   relief only (no rays)
//   float    woodEndgrainReliefMax(s), woodEndgrainReliefLip(s);         field bounds
//   WoodEndgrainLook woodEndgrainLook(Endgrain e, vec3 nWood);   orientation-aware albedo/rough
//   float    woodEndgrainSheen(Endgrain e, vec3 n, vec3 l, vec3 v);  silver-grain satin lobe
//   Endgrain woodEndgrain(vec2 p, float ringPitch, float seed[, WoodEndgrainSpec s]);  draft call:
//            2D end-grain slice z = 0, px = .0008.
//
// Spec (WoodEndgrainSpec), world units unless stated.                 default    range
//   ringPitch     mean ring width (> 0; clamped to 1e-4)                 .03       [.008, .2]
//   ringVar       ring-width variation (year + climate), unitless         .7        [0, .8]
//   eccentric     off-centre growth, fraction of r                        .10       [0, .4]
//   wobble        ring outline lobing, fraction of r                      .09       [0, .25]
//   ringNoise     small ring wiggle, fraction of a ring                   .12       [0, .5]
//   axisTilt      pith-axis slope per unit z (x, y)                   (.012,-.018)  |.| ≤ .15
//   axisBend      pith-axis lateral bend amplitude (λ ≈ 3 units)           .015      [0, .1]
//   earlyWidth    pore-zone width (absolute, ±40 % along the ring)        .0075     [0, .03]
//   transition    earlywood -> latewood ramp width                        .003      [0, .01]
//   vesselRadius  mean earlywood vessel radius                            .0016     [0, .004]
//   vesselDensity fraction of earlywood lattice sites filled              .92       [0, 1]
//   vesselJitter  position jitter, fraction of a cell                     .5        [0, 1]
//   vesselWander  lateral tube wander amplitude along z                   .0003     [0, .0015]
//   tyloses       fraction of heartwood vessels plugged                   .35       [0, 1]
//   lateVessel    mean latewood vessel radius                             .00045    [0, .001]
//   flameDensity  fraction of latewood sites filled inside flames         .75       [0, 1]
//   flameSpacing  tangential spacing of latewood flames                   .006      [.002, .02]
//   parenchyma    tangential parenchyma line amount                       .35       [0, 1]
//   rays          ray amount (0 = off)                                    1         [0, 1]
//   raySpacing    uniseriate ray tangential spacing                       .0025     [.001, .01]
//   rayWidth      uniseriate ray width (0 = none)                         .00025    [0, .001]
//   rayHeight     uniseriate ray lens cell height along z                 .006      [.001, .03]
//   broadSpacing  broad ray tangential spacing                            .009      [.003, .05]
//   broadWidth    broad ray max width (0 = none)                          .0042     [0, .008]
//   broadHeight   broad ray lens cell height along z                      .08       [.01, .3]
//   rayDeflect    ray push around large vessels, fraction of radius       .8        [0, 1]
//   rayDip        ring dip at broad rays, fraction of a ring              .06       [0, .2]
//   poreDepth     pit depth of the largest vessel (relief)                .0007     [0, .0015]
//   proud         latewood standing proud of earlywood (relief, 4 µm)     .00004    [0, .0005]
//   heartRadius   heartwood/sapwood boundary radius (1e3 = all heart)     1e3       > 0
//   seed          any float                                               0
//
// Result (Endgrain). Draft fields: early (earlywood mask), pore (open pore mask), ray, ring
// (year index), grain (fibre noise). New: phase, density, tone, ringWidth, radius, vessel,
// latePore, tylose, vesselRim, vesselDepth, rayBroad, parenchyma, flame, heart, height, grainDir /
// radialDir / tangentDir (orthonormal growth frame in wood coordinates), color (sRGB suggestion).
//
// Numerical bounds.
//   * |∇height| ≤ woodEndgrainReliefLip = [2.6·poreDepth/vesselRadius (smoothstep pit wall
//     .75·r wide, slope 1.5/.75 = 2, ×1.3 for the radial/tangential coordinate distortion of
//     g, S' and the oval) + 1.5·proud/.0004 (filtered boundary) + 1.1·proud/transition] ×
//     (1 + rayDip·pitch·(1.5/wd + π/broadHeight + 15.7 + 18.75)) (the ring-dip
//     shift of the ring coordinate: tangential window, z cosine, radial stack drift, start ramp);
//     defaults L ≈ 2.3. A field d − h over an exact base d is divided by sqrt(1 + L²) near the
//     surface and blended smoothly into d − reliefMax farther out (both lower bounds, so every
//     blend is one: no jump at the handover). Measured lipMax .8 with STEP_SCALE .8 (|∇| ≤ 1).
//   * The broad-ray search spans ±2 cells: any ray outside it is ≥ 2.27 cells ≥ 1.59·broadSpacing
//     away (cells ≥ .7·spacing), minus ≤ .0014 of relative wander, which exceeds the dip window
//     wd ≤ .9·broadSpacing for broadSpacing ≥ .002, so the dip weight never switches.
//   * Integer cell counts per ring (ne, nl, nf, n_m) make all angular lattices wrap exactly; cell
//     ids hash mod the count. Searches: earlywood 3 rows × 3 cells, latewood 3 × 3 + 3 flames,
//     rays ≤ 14 levels × ≤ 2 odd candidates per population (break below .7·r_m).
//   * Every feature is gated so a 0 amount exits before any division (ringPitch, transition,
//     spacings, widths and heights are clamped ≥ 1e-4 / 1e-5 / 1e-6 where they divide);
//     descending smoothsteps are written as 1 − smoothstep with distinct edges.
//   * Recommended STEP_SCALE .8 with the scene's field (relief band only near the surface).
//   Cost: woodEndgrainHeight ≈ 4 vnoise + 21 hash33 + 18 sin + the broad-ray hierarchy (≤ 8 levels
//   × ≤ 3 odd candidates × 2 hash33, needed for the ring dip); Volume adds the uniseriate rays
//   (≈ 30 hash33) and 3 vnoise. Hero 2400×1800 ≈ 0.3 s drawMs on a shared M4.
//
// Changes from the draft. Draft: a 2D function, rings = fract of a warped radius (corduroy of
// equal grooves, symmetric early/late), pores = uniform sprinkle on a grid in p, rays = cos(53·θ)
// spokes with an atan seam, no 3D, no side grain. Now: a 3D volume with tilted/bent pith axis,
// lobed eccentric rings with year-to-year width variation, absolute earlywood pore band with
// abrupt boundary, ring-porous vessel rows + latewood flames as tubes along the grain (grooves
// on side grain), tyloses, broad + uniseriate lens-shaped ray sheets (flecks on quartersawn,
// dashes on flatsawn), parenchyma, heart/sapwood, bounded micro-relief, pixel-footprint
// filtering, growth frame and an orientation-aware look. `woodEndgrain(p, ringPitch, seed)`
// keeps its signature and fields; `ring` is still the year index; `pore`/`ray` keep their
// meaning but are filtered masks; it now evaluates the volume at z = 0 with default anatomy.
//
// Known limitations. Vessel perforation plates, pits and fibre cells are not modelled (fibre
// "grain" is noise). Ring-width variation is a smooth function of radius, so it is identical all
// round the stem (real narrow rings can be locally missing / wedging). Latewood vessels are
// gated by a flame field evaluated at p (not per vessel), so a vessel straddling a flame edge is
// slightly shrunk on one side. Rays deflect only around the nearest earlywood vessel. The relief
// is a height over the base surface along its normal; pores are pits of bounded depth (real
// vessels are open tubes), saw marks / tear-out are not modelled. Knots and compression wood
// are absent. The ring dip at broad rays also shifts ring stripes along the grain on side faces
// (±rayDip·pitch over a ray cell): visible as wavy grooves above rayDip ≈ .1.
// =============================================================================

struct WoodEndgrainSpec {
    float ringPitch, ringVar, eccentric, wobble, ringNoise;
    vec2  axisTilt; float axisBend;
    float earlyWidth, transition;
    float vesselRadius, vesselDensity, vesselJitter, vesselWander, tyloses;
    float lateVessel, flameDensity, flameSpacing, parenchyma;
    float rays, raySpacing, rayWidth, rayHeight, broadSpacing, broadWidth, broadHeight, rayDeflect, rayDip;
    float poreDepth, proud, heartRadius, seed;
};

WoodEndgrainSpec woodEndgrainSpec() {
    return WoodEndgrainSpec(
        .03, .7, .10, .09, .12,
        vec2(.012, -.018), .015,
        .0075, .003,
        .0016, .92, .5, .0003, .35,
        .00045, .75, .006, .35,
        1., .0025, .00025, .006, .009, .0042, .08, .8, .06,
        .0007, .00004, 1e3, 0.);
}

// Result. The first five fields are the draft's (same meaning); the rest are new.
struct Endgrain {
    float early;        // earlywood mask 1 (pore zone) .. 0 (latewood)
    float pore;         // open-pore mask (earlywood lumen, latewood lumen x .8), pixel-filtered
    float ray;          // medullary-ray mask (all rays), pixel-filtered
    float ring;         // ring (year) index k, counted from the pith
    float grain;        // fibre streak noise 0..1 (stretched along the grain, faded below the pixel)
    float phase;        // ring phase f in [0,1): 0 = start of the year (pith side), 1 = ring boundary
    float density;      // cell-wall density .25 (earlywood) .. ~.98 (terminal latewood), boundary-filtered
    float tone;         // end-grain tone ramp 0 (earlywood) .. 1 (ring end), boundary/pixel-filtered
    float ringWidth;    // local ring width, world units
    float radius;       // distance to the pith axis, world units
    float vessel;       // earlywood vessel lumen coverage (open + filled)
    float latePore;     // latewood vessel lumen coverage
    float tylose;       // fraction of the vessel coverage that is tylose-filled
    float vesselRim;    // light cell-wall ring around open earlywood vessels
    float vesselDepth;  // depth profile 0 (lumen edge) .. 1 (deepest) of the dominant open vessel
    float rayBroad;     // broad (multiseriate, oak "silver grain") ray mask
    float parenchyma;   // tangential parenchyma lines in the latewood
    float flame;        // latewood flame (vessel group) field 0..1
    float heart;        // 1 heartwood, 0 sapwood
    float height;       // micro-relief of a sawn/planed surface, world units (+ proud, - pit)
    vec3  grainDir;     // fibre / stem axis direction (wood coordinates)
    vec3  radialDir;    // pith -> bark
    vec3  tangentDir;   // along the ring (= normal of the ray sheets)
    vec3  color;        // sRGB albedo suggestion for an end-grain cut (normal-independent)
};

struct WoodEndgrainLook { vec3 albedo; float rough; };

// ---------------------------------------------------------------- helpers
// 1D value noise, quintic fade: (value 0..1, derivative); |derivative| <= 1.875.
vec2 woodEndgrain_n1(float x) {
    float i = floor(x), f = x - i;
    float u = f * f * f * (f * (f * 6. - 15.) + 10.), du = 30. * f * f * (f * (f - 2.) + 1.);
    // values pushed toward 0/1 so neighbouring years differ strongly (some rings half, some double)
    float a = smoothstep(.15, .85, hash11(i)), b = smoothstep(.15, .85, hash11(i + 1.));
    return vec2(a + (b - a) * u, (b - a) * du);
}
// Box-filter coverage of the band |d| < halfw by a pixel of half-width a (exact 1D overlap).
float woodEndgrain_cover(float d, float halfw, float a) {
    a = max(a, 1e-7);
    return clamp((min(d + halfw, a) - max(d - halfw, -a)) / (2. * a), 0., 1.);
}

// One ray population: hierarchical lattices n_m = 8·2^m (odd indices start at r_m·(.7..1.3)),
// lens-shaped sheets stacked along z. Returns the pixel-filtered mask (soft-edged for broad rays).
// dip (broad only) = smooth ring-dip weight 0..1: independent of the pixel and of the lens outline,
// zero at every z-cell wall and at the ray start, window wd = min(2.5·broadWidth, .9·broadSpacing),
// and the search covers ±2 cells (see the bounds note in the header) so it never switches.
float woodEndgrain_rays(float r, float theta, float z, float a, float push, WoodEndgrainSpec s,
                        bool broad, out float dip) {
    dip = 0.;
    float wid0 = broad ? s.broadWidth : s.rayWidth;
    if (wid0 <= 0. || s.rays <= 0.) return 0.;
    float rs = max(broad ? s.broadSpacing : s.raySpacing, 1e-4);
    float H = max(broad ? s.broadHeight : s.rayHeight, 1e-4);
    float pop = broad ? 1. : 0.;
    int span = broad ? 2 : 1;
    float ray = 0.;
    for (int mm = 0; mm < 14; mm++) {
        float m = float(mm);
        float nm = 8. * exp2(m);
        float rm = rs * nm / TAU;
        if (mm > 0 && r < .7 * rm) break;
        float u = theta / TAU * nm, cwr = TAU * r / nm;
        float i0 = floor(u);
        for (int di = -2; di <= 2; di++) {
            if (di < -span || di > span) continue;
            float i = i0 + float(di);
            if (mm > 0 && mod(i, 2.) < .5) continue;
            vec3 h = hash33(vec3(mod(i, nm) + .5, m * 7.3 + 1.1 + 31. * pop, s.seed + 11.7));
            if (broad && h.x < .2) continue;                // irregular broad-ray spacing
            float rstart = mm == 0 ? 0. : rm * (.7 + .6 * h.y);
            float startT = smoothstep(rstart, rstart + (broad ? .08 : .02), r);
            if (startT <= 0.) continue;
            // lens sheets stacked along the grain; the stack phase drifts with r so a ray is also
            // radially interrupted (broad rays only weakly: they cross many rings)
            float zeta = z / H + h.z * 17. + (broad ? .2 * sin(r * 25. + h.y * 30.) : .45 * sin(r * 400. + h.y * 30.));
            float jz = floor(zeta), fz = zeta - jz - .5;
            vec3 h2 = hash33(vec3(mod(i, nm) + .5, jz + .5, m + s.seed * 3.1 + 5.3 + 17. * pop));
            float uc = i + .5 + (h.y - .5) * .3 + (h2.z - .5) * .15;
            // rays are not perfectly radial: a slow tangential wander (a quartersawn face cuts
            // each broad sheet more than once -> separate silver-grain flecks)
            float wan = broad ? .0007 * sin(r * 70. + h.x * 40.) : .00008 * sin(r * 300. + h.x * 40.);
            float dt = (u - uc) * cwr + wan - push;
            if (broad) {
                float zw = .5 - .5 * cos(TAU * (fz + .5));
                float wd = max(min(2.5 * s.broadWidth, .9 * rs), 1e-5);
                dip = max(dip, (1. - smoothstep(0., wd, abs(dt))) * zw * startT * (.5 + .5 * h2.z));
            }
            float hh = broad ? .5 * (.6 + .35 * h2.x) : .5 * (.35 + .6 * h2.x);
            float cz = (h2.y - .5) * (1. - 2. * hh);
            float lz = 1. - (fz - cz) * (fz - cz) / (hh * hh);
            if (lz <= 0.) continue;
            float wid = wid0 * (broad ? .45 + .95 * h2.z * h2.z : .7 + .6 * h2.z) * sqrt(lz) * startT;
            float c = broad ? (1. - smoothstep(.3, 1., abs(dt) / (.5 * wid + a))) * min(1., wid / (2. * a))
                            : woodEndgrain_cover(dt, .5 * wid, a);
            ray = max(ray, c);
        }
    }
    return ray * s.rays;
}
// ---------------------------------------------------------------- core evaluation
// full = false: ring coordinate + vessels + relief only (used by the distance field).
Endgrain woodEndgrain_eval(vec3 p, float px, WoodEndgrainSpec s, bool full) {
    float pitch = max(s.ringPitch, 1e-4);
    float sd = s.seed;
    float a = max(px, 1e-6) * .7;                       // pixel filter half-width

    // ---- pith axis (tilted + gently bent along the grain) and ring shape
    float z = p.z;
    vec2 ph = vec2(sd * 1.37 + .4, sd * 2.11 + 2.3);
    vec2 axis = s.axisTilt * z + s.axisBend * vec2(sin(z * 2.3 + ph.x), sin(z * 1.7 + ph.y));
    vec2 axisD = s.axisTilt + s.axisBend * vec2(2.3 * cos(z * 2.3 + ph.x), 1.7 * cos(z * 1.7 + ph.y));
    vec2 q = p.xy - axis;
    float r = length(q);
    vec2 dir = r > 1e-7 ? q / r : vec2(1, 0);
    vec3 so = vec3(sd * 3.17, sd * 1.93, sd * 2.71);
    vec3 sp = vec3(dir * 1.6, z * .6) + so;
    float lob = .65 * vnoise(sp) + .35 * vnoise(sp * 2.3 + 7.7) - .5;
    vec2 ed = vec2(cos(sd * 2.4 + 1.), sin(sd * 2.4 + 1.));
    float g = max(1. + s.eccentric * dot(dir, ed) + 2. * s.wobble * lob, .2);
    float theta = atan(q.y, q.x);
    // broad rays first: growth rings dip slightly (toward the pith) where they cross a broad ray
    float dipW = 0., rayB = 0.;
    if (s.broadWidth > 0. && s.rays > 0.) rayB = woodEndgrain_rays(r, theta, z, a, 0., s, true, dipW);
    float rEff = r * g + 2. * s.ringNoise * pitch * (vnoise(vec3(q / (pitch * 4.), z * 3.) + so.zxy) - .5)
               + s.rayDip * pitch * dipW;

    // ---- year coordinate: monotone warp of t with slow (climate) and per-year width variation
    float t = max(rEff, 0.) / pitch;
    vec2 n1 = woodEndgrain_n1(t + sd * 13.1);
    vec2 n2 = woodEndgrain_n1(t * .19 + sd * 5.3 + 40.);
    float v = clamp(s.ringVar, 0., .8) / 1.875;
    float S = t + v * (.9 * (n1.x - .5) + 1.6 * (n2.x - .5));
    float dS = 1. + v * (.9 * n1.y + .304 * n2.y);     // >= 1 - 1.204 ringVar >= .037
    float k = floor(S), f = S - k;
    float W = pitch / max(dS * g, .05);                 // local ring width, world
    float rho = f * W;                                  // distance from the ring start, world
    float rk = max((k + .5) * pitch, .5 * pitch);       // nominal ring radius (cell counts)

    // ---- earlywood (pore zone) width: absolute, varies along the ring and from year to year
    float ewN = vnoise(vec3(q / .02, k * 1.37 + sd));
    float ew = min(s.earlyWidth * (.6 + .8 * ewN), .55 * W);
    float tr = max(s.transition, 1e-5);
    float early = 1. - smoothstep(ew, ew + tr, rho);
    float lateStart = ew + .5 * tr;
    float lpos = clamp((rho - lateStart) / max(W - lateStart, 1e-5), 0., 1.);

    // ---- density ramp with abrupt (filtered) ring boundary
    float dens = mix(.25, .78, 1. - early) + .2 * smoothstep(.55, 1., lpos);
    float db = min(rho, W - rho);
    float bw = max(2. * a, .0004);
    float bmix = 1. - smoothstep(0., bw, db);
    dens = mix(dens, .615, bmix);
    float unres = smoothstep(.25 * W, W, 2. * a);       // rings below the pixel: mean density
    dens = mix(dens, .55, unres);
    float tone = (1. - early) * mix(.3, 1., smoothstep(0., 1., f));
    tone = mix(mix(tone, .5, bmix), .55, unres);

    float heart = 1. - smoothstep(s.heartRadius - .004, s.heartRadius + .004, rEff);

    // ---- earlywood vessels: 1-3 staggered rows of large tubes along the grain
    float lum = 0., pit = 0., rim = 0., tyl = 0., vdep = 0.;
    float nearM = 1e3, nearDr = 0., nearDt = 1e3, nearRv = 0.;
    float rv = s.vesselRadius;
    if (rv > 0. && s.vesselDensity > 0. && rho < ew + 2. * rv + s.vesselWander) {
        float rowSp = 2.3 * rv, cellT = 2.45 * rv;
        float ne = max(3., floor(TAU * rk / cellT));
        float cw = TAU * r / ne;
        for (int jj = 0; jj < 3; jj++) {
            float j = float(jj);
            float rowFill = clamp((ew - j * rowSp) / rowSp * 1.5, 0., 1.);
            if (rowFill <= 0.) continue;
            float u = theta / TAU * ne + .5 * j;
            float i0 = floor(u);
            for (int di = -1; di <= 1; di++) {
                float i = i0 + float(di);
                vec3 h = hash33(vec3(mod(i, ne) + .5, k + 3.7 * j + .25, sd + 1.3));
                if (h.y > s.vesselDensity * (jj == 0 ? 1. : .85)) continue;
                float rvi = rv * (.62 + .6 * h.z) * mix(.55, 1., rowFill) * (jj == 2 ? .8 : 1.);
                float zph = h.x * TAU * 3.;
                float wr = s.vesselWander * sin(z * (20. + 15. * h.z) + zph);
                float wt = s.vesselWander * sin(z * (18. + 17. * h.x) + 1.7 * zph);
                float rc = max((j + .5) * rowSp + s.vesselJitter * (h.z - .5) * .35 * rowSp + wr, 1.3 * rvi + .0002);
                float dr = (rho - rc) / (1. + .3 * h.x);  // oval, radially elongated
                float dt = (u - (i + .5 + s.vesselJitter * (h.x - .5) * .4)) * cw - wt;
                float dv = length(vec2(dr, dt));
                float c = clamp((rvi + a - dv) / (2. * a), 0., 1.);
                float pf = (1. - smoothstep(.25 * rvi, rvi, dv)) * rvi / rv;
                bool filled = hash11(h.y * 91.7 + h.z * 13.1) < s.tyloses * heart;
                if (c > lum) { lum = c; tyl = filled ? 1. : 0.; vdep = 1. - smoothstep(.1 * rvi, rvi, dv); }
                pit = max(pit, pf * (filled ? .3 : 1.));
                rim = max(rim, woodEndgrain_cover(dv - 1.18 * rvi, .18 * rvi, a) * (filled ? .3 : 1.));
                float m = dv / rvi;
                if (m < nearM) { nearM = m; nearDr = dr; nearDt = dt; nearRv = rvi; }
            }
        }
        float vis = 1. - smoothstep(.6 * rv, 1.6 * rv, a);
        float meanE = .51 * s.vesselDensity * early;
        lum = mix(meanE, lum, vis);
        rim *= vis;
        pit *= vis;
    }

    // ---- latewood: small vessels in oblique / dendritic flames
    float flame = 0., llum = 0., lpit = 0.;
    float rl0 = s.lateVessel;
    if (rl0 > 0. && s.flameDensity > 0. && rho > lateStart - 2. * rl0) {
        float nf = max(3., floor(TAU * rk / max(s.flameSpacing, 1e-4)));
        float uf = theta / TAU * nf, cwf = TAU * r / nf;
        float yr = rho - lateStart;
        for (int di = -1; di <= 1; di++) {
            float i = floor(uf) + float(di);
            vec3 h = hash33(vec3(mod(i, nf) + .5, k + 51.3, sd + 7.1));
            float ob = (h.x - .5) * 1.4;
            float hw = max(.5 * (.45 + .5 * h.y) * (1. - .5 * lpos) * step(.18, h.z) * cwf, 1e-6);
            float dc = (uf - (i + .5 + (h.z - .5) * .4)) * cwf - ob * yr
                     + .0007 * sin(yr * 900. + h.y * 20.) * lpos;
            flame = max(flame, 1. - smoothstep(.55 * hw, hw, abs(dc)));
        }
        float lc = 2.7 * rl0;
        float nl = max(3., floor(TAU * rk / lc)), cwl = TAU * r / nl;
        float ul = theta / TAU * nl;
        float jl0 = floor(yr / lc);
        float fl = smoothstep(.2, .7, flame);
        for (int dj = -1; dj <= 1; dj++) {
            float j = jl0 + float(dj);
            if (j < 0.) continue;
            float ur = ul + .5 * mod(j, 2.);
            float i0 = floor(ur);
            for (int di = -1; di <= 1; di++) {
                float i = i0 + float(di);
                vec3 h = hash33(vec3(mod(i, nl) + .5, j * 1.71 + k * .13 + .5, sd + 3.3));
                if (h.y > s.flameDensity) continue;
                float rc = max(lateStart + (j + .5 + (h.x - .5) * .5) * lc, lateStart + rl0);
                float rvl = rl0 * (.6 + .6 * h.z) * mix(1., .55, lpos) * fl;
                rvl *= clamp((W - rc - rvl) / max(rvl, 1e-6), 0., 1.);
                if (rvl <= 0.) continue;
                float dt = (ur - (i + .5 + (h.x - .5) * .5)) * cwl;
                float dv = length(vec2(rho - rc, dt));
                llum = max(llum, clamp((rvl + a - dv) / (2. * a), 0., 1.));
                lpit = max(lpit, (1. - smoothstep(.25 * rvl, rvl, dv)) * rvl / max(rv, rl0));
            }
        }
        float visl = 1. - smoothstep(.6 * rl0, 1.6 * rl0, a);
        llum = mix(.22 * s.flameDensity * fl * (1. - early), llum, visl);
        lpit *= visl;
    }

    // ---- micro relief: latewood stands proud, pores are pits of bounded depth
    float hgt = s.proud * clamp((dens - .25) / .73, 0., 1.) - s.poreDepth * max(pit, .6 * lpit);

    Endgrain e;
    e.early = early; e.ring = k; e.phase = f; e.density = dens; e.ringWidth = W; e.radius = r; e.tone = tone;
    e.vessel = lum; e.latePore = llum; e.tylose = tyl; e.vesselRim = rim; e.vesselDepth = vdep;
    e.pore = max(lum * (1. - .7 * tyl), .8 * llum);
    e.flame = flame; e.heart = heart; e.height = hgt;
    e.ray = 0.; e.rayBroad = rayB; e.parenchyma = 0.; e.grain = .5;
    vec3 L = normalize(vec3(axisD, 1.));
    vec3 R = normalize(vec3(dir, 0.) - L * dot(vec3(dir, 0.), L));
    e.grainDir = L; e.radialDir = R; e.tangentDir = cross(L, R);
    e.color = vec3(.6, .45, .3);
    if (!full) return e;

    // ---- medullary rays: uniseriate population (broad rays were evaluated above), pushed
    // tangentially around the nearest earlywood vessel (rays bend around large pores)
    float ray = rayB;
    if (s.rays > 0.) {
        float push = 0.;
        if (nearRv > 0.) {
            push = sign(nearDt) * s.rayDeflect * nearRv * (1. - smoothstep(.5 * nearRv, 2.2 * nearRv, abs(nearDr)))
                 * (1. - smoothstep(nearRv, 3. * nearRv, abs(nearDt)));
        }
        float dummy;
        ray = max(ray, woodEndgrain_rays(r, theta, z, a, push, s, false, dummy));
        float clear = 1. - max(lum * (1. - tyl), llum);
        ray *= clear; rayB *= clear;
    }

    // ---- tangential parenchyma lines in the latewood (oak: apotracheal bands)
    float par = 0.;
    if (s.parenchyma > 0.) {
        float ps = .0011;
        float y = (rho - lateStart) / ps + .8 * vnoise(vec3(q / .004, k + sd));
        float d = (fract(y) - .5) * ps;
        par = s.parenchyma * woodEndgrain_cover(d, .00008, a) * smoothstep(.0, .15, lpos) * (1. - smoothstep(.85, 1., lpos));
    }

    // ---- fibre streaks (stretched along the grain), faded below the pixel
    float gr = .6 * vnoise(vec3(q / .0012, z / .04) + so) + .4 * vnoise(vec3(q / .0004, z / .012) + so.yzx);
    gr = mix(gr, .5, smoothstep(.0003, .0016, a));

    e.ray = ray; e.rayBroad = rayB; e.parenchyma = par; e.grain = gr;

    // ---- normal-independent colour suggestion (white-oak heartwood, end-grain cut)
    float rt = hash11(k * 1.31 + sd * 7.7);
    vec3 col = mix(vec3(.70, .55, .36), vec3(.55, .40, .24), clamp((dens - .25) / .73, 0., 1.));
    col *= mix(.94 + .1 * rt, 1., bmix) * (.92 + .16 * gr);
    col = mix(col, vec3(.80, .70, .52), .8 * (1. - heart));
    col = mix(col, vec3(.76, .62, .42), .5 * par);
    col = mix(col, vec3(.80, .66, .47), .85 * ray);
    col = mix(col, col * 1.12, .5 * rim);
    col = mix(col, vec3(.12, .08, .05), lum * (1. - tyl));
    col = mix(col, vec3(.55, .43, .28), lum * tyl);
    col = mix(col, vec3(.24, .16, .09), .85 * llum);
    e.color = col;
    return e;
}

// ---------------------------------------------------------------- public API
// 3D volume. p in wood coordinates (z ~ stem axis, pith axis through the origin at z = 0),
// px = pixel footprint at p in world units (0 = unfiltered).
Endgrain woodEndgrainVolume(vec3 p, float px, WoodEndgrainSpec s) { return woodEndgrain_eval(p, px, s, true); }

// Micro-relief only (ring coordinate + vessels): cheaper, for distance fields.
float woodEndgrainHeight(vec3 p, float px, WoodEndgrainSpec s) { return woodEndgrain_eval(p, px, s, false).height; }
// Bounds of the relief: max |height| and Lipschitz constant of height (world units / world unit).
float woodEndgrainReliefMax(WoodEndgrainSpec s) { return max(s.proud, s.poreDepth) + 1e-5; }
float woodEndgrainReliefLip(WoodEndgrainSpec s) {
    float pits = s.vesselRadius > 0. ? 2.6 * s.poreDepth / s.vesselRadius : 0.;
    float base = pits + 1.5 * s.proud / .0004 + 1.1 * s.proud / max(s.transition, 1e-5);
    // ring dip at broad rays shifts the ring coordinate: |∇(dip·rayDip·pitch)| over the dip
    // window (tangential), the z-cell cosine window, the radial stack drift and the start ramp
    float dip = (s.rays > 0. && s.broadWidth > 0.)
        ? s.rayDip * s.ringPitch * (1.5 / max(min(2.5 * s.broadWidth, .9 * max(s.broadSpacing, 1e-4)), 1e-5)
                                    + PI / max(s.broadHeight, 1e-4) + 15.7 + 18.75)
        : 0.;
    return base * (1. + dip);
}

// Shading: orientation-aware albedo (sRGB) and roughness. n = surface normal in wood coordinates.
WoodEndgrainLook woodEndgrainLook(Endgrain e, vec3 n) {
    float endF = abs(dot(n, e.grainDir));
    float qF = abs(dot(n, e.tangentDir));   // quartersawn: the surface lies in a ray sheet
    float fF = abs(dot(n, e.radialDir));    // flatsawn: the rays are cut across
    vec3 w = pow(vec3(endF, qF, fF), vec3(4.));
    w /= max(w.x + w.y + w.z, 1e-5);
    float e2 = endF * endF;
    float rt = hash11(e.ring * 1.31);
    float dd = clamp((e.density - .25) / .73, 0., 1.);
    // Tone per ring. End grain: light earlywood ramping into darker dense latewood, darkest at the
    // boundary. Side grain: latewood nearly uniform (a gradual ramp reads as fluting there).
    float tone = e.tone;
    vec3 cEnd = mix(vec3(.80, .64, .43), vec3(.62, .45, .27), tone);
    cEnd = mix(cEnd, vec3(.46, .31, .17), .7 * smoothstep(.86, 1., dd));
    vec3 cSide = mix(vec3(.70, .54, .35), vec3(.64, .47, .29), smoothstep(0., .3, dd));
    cSide = mix(cSide, vec3(.52, .36, .21), .55 * smoothstep(.86, 1., dd));
    vec3 col = mix(cSide, cEnd, e2);
    col *= (.95 + .08 * rt) * (.9 + .2 * e.grain);
    col = mix(col, vec3(.80, .70, .52), .8 * (1. - e.heart));
    col = mix(col, vec3(.78, .64, .44), .5 * e.parenchyma);
    col = mix(col, vec3(.74, .60, .41), .3 * e.flame * (1. - e.early) * endF);
    // Rays: pale ribbons on end grain; on quartersawn faces a satin fleck only a little lighter
    // than the wood (its sheen comes from woodEndgrainSheen); dark lens dashes on flatsawn faces.
    vec3 rayCol = w.x * vec3(.88, .76, .57) + w.y * mix(col, vec3(.84, .72, .53), .15) + w.z * vec3(.40, .27, .15);
    col = mix(col, rayCol, .3 * e.ray);
    col = mix(col, rayCol, .55 * e.rayBroad);
    col = mix(col, col * 1.2, .9 * e.vesselRim * endF);
    // Open vessels: dark brown lumen, deepest in the centre (depth shading); on side grain the
    // grooves are seen at a shallower angle and are less dark.
    vec3 lumEnd = mix(vec3(.26, .16, .085), vec3(.085, .05, .028), e.vesselDepth);
    vec3 lumCol = mix(vec3(.32, .22, .13), lumEnd, endF);
    col = mix(col, lumCol, e.vessel * (1. - e.tylose));
    col = mix(col, vec3(.56, .44, .29), e.vessel * e.tylose);
    col = mix(col, mix(vec3(.36, .25, .15), vec3(.20, .13, .07), endF), .85 * e.latePore);
    col *= mix(vec3(1.), vec3(.88, .81, .72), e2);       // end grain reads darker (open cell ends)
    float rough = mix(.42, .62, e2);
    rough -= .1 * e.rayBroad * w.y;                      // silver-grain flecks are satin
    rough = mix(rough, .85, e.vessel * (1. - e.tylose));
    rough = mix(rough, .3, e.vessel * e.tylose);
    return WoodEndgrainLook(col, rough);
}

// Satin sheen of broad-ray flecks on (near-)quartersawn faces. The ray cells run radially, so the
// highlight is an anisotropic Kajiya-Kay lobe around the radial direction: it slides along the
// fleck as the light/view move. Returns a factor for the key-light radiance (includes n·l).
// n, l, v in wood coordinates (unit).
float woodEndgrainSheen(Endgrain e, vec3 n, vec3 l, vec3 v) {
    float qF = abs(dot(n, e.tangentDir));
    vec3 h = l + v;
    float th = dot(e.radialDir, h) / max(length(h), 1e-5);
    float lobe = pow(sqrt(max(1. - th * th, 0.)), 80.);
    return e.rayBroad * qF * qF * lobe * max(dot(n, l), 0.);
}

// Draft-compatible 2D end-grain slice (z = 0) at the given ring pitch; spec overload.
Endgrain woodEndgrain(vec2 p, float ringPitch, float seed, WoodEndgrainSpec s) {
    s.ringPitch = ringPitch; s.seed = seed;
    return woodEndgrainVolume(vec3(p, 0.), .0008, s);
}
Endgrain woodEndgrain(vec2 p, float ringPitch, float seed) { return woodEndgrain(p, ringPitch, seed, woodEndgrainSpec()); }
