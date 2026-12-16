# Third-party shader notices

These notices cover the identified shader helpers. Other sources and methods are listed in [credit.md](credit.md).

## David Hoskins — Hash without Sine

Variants of this hash appear in the sculpt and material common layers, the fur, fibre, leaf and terrain studies identified in the per-file credits, and the following study-union shaders. These are mechanical 11, construction 01–09, textiles 05–14, wear 10–16, liquids 01–15, ice 01–11, plants 01–16 and animal 01–02, plus 136 standalone studies across the expansion collections (`deformation` 04–10, `skin`, `ceramics`, `food`, `granular`, `thermal`, `metals`, `foams`, `electronics`, `fungi_marine`, `urban`, `vfx_palette`, `vfx_stylized`, `vfx_realistic`, and `vfx_animated`) and [`volumes/lib/41_sparse_fog_sun_shaft.glsl`](credit.md#shader-volumes-lib-41-sparse-fog-sun-shaft). The [per-file credits](credit.md) identify each use. [Original shader](https://www.shadertoy.com/view/4djSRW) · [Published copy with notice](https://github.com/dartmouth-vcl/sparse-conv-gpis-shadertoy/blob/master/hash.glsl)

```text
Copyright (c)2014 David Hoskins.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Stephen Hill — ACES fitted transform

The terrain studies listed in [the credits](credit.md) use Hill’s fit, including its input and output matrices. Baking Lab credits Hill for the implementation and distributes it under the following license. [ACES.hlsl](https://github.com/TheRealMJP/BakingLab/blob/master/BakingLab/ACES.hlsl) · [Baking Lab license](https://github.com/TheRealMJP/BakingLab/blob/master/LICENSE)

```text
MIT License

Copyright (c) 2016 MJP

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Krzysztof Narkowicz — ACES Filmic Tone Mapping Curve

The eleven fibre studies, eleven leaf studies, fur studies 01–09, mechanical studies 01–10, plant studies 16–17, 143 standalone studies across the expansion collections, and [`volumes/lib/41_sparse_fog_sun_shaft.glsl`](credit.md#shader-volumes-lib-41-sparse-fog-sun-shaft) use Narkowicz’s five-coefficient fit. The author offers the implementation under CC0 or MIT. GLSL Studies uses this curve under the [CC0 dedication](https://creativecommons.org/publicdomain/zero/1.0/). [Author’s publication and terms](https://knarkowicz.wordpress.com/2016/01/06/aces-filmic-tone-mapping-curve/)

## Inigo Quilez — box and capped-cylinder distance functions

The material and sculpt common layers use Quilez’s box and capped-cylinder functions. Sculpt tools 21, 22 and 25 and the standalone studies listed in the [per-file credits](credit.md) use his SDF primitives, quadratic smooth minimum/maximum, or tetrahedral gradient. Microsoft’s sample preserves Quilez’s MIT notice alongside the primitives.

### Quadratic distance blends

The material and sculpt common layers mix signed distances using Quilez’s quadratic smooth minimum and maximum. The per-shader entries identify local versions of these blends. Microsoft’s sample publishes the polynomial forms with Quilez’s MIT notice. [DirectX source and notice](https://github.com/microsoft/DirectX-Graphics-Samples/blob/35f6060f2e1884c9807a965a265fa5c6b0326995/Samples/Desktop/D3D12Raytracing/src/D3D12RaytracingProceduralGeometry/SignedDistancePrimitives.hlsli) · [Per-shader credits](credit.md#code-adapted-from-published-snippets)

### Voronoi edges

The common layers’ `voronoi2` and `voronoi3`, the citrus study’s `citrusVoronoi`, and `leaves/lib/11_curled_leaf.glsl`’s `areoleNet` use Quilez’s nearest-cell and bisector search. Cycles identifies the original Voronoi shaders and records Quilez’s 2013 MIT grant for them. [Original Voronoi edges shader](https://www.shadertoy.com/view/ldl3W8) · [Cycles attribution and SPDX notice](https://github.com/blender/blender/blob/c7fc78b81ecb8beb332d064f572d8e2ed9219717/intern/cycles/kernel/svm/voronoi.h#L8-L23)

### Round cone and ellipsoid

The wax study uses Quilez’s round cone between two sphere centers. The kelp study, `plants/lib/17_weathered_hollow_seed_capsule.glsl`, and fur studies 01–03 and 05–10 use his ellipsoid distance bound. A published copy of his primitives demo includes both functions and the original MIT notice. [Original primitives shader](https://www.shadertoy.com/view/Xds3zN) · [Copy with the original notice](https://codepen.io/kynd/pen/dyxzyjV)

The following MIT notice covers the Quilez helpers identified above.

```text
MIT License
Copyright(c) 2013 Inigo Quilez

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files(the Software), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is furnished
to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS
OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR
IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

## Austin Appleby — MurmurHash3 finalizer

The following studies adapt the integer-mixing rounds from Austin Appleby’s `fmix32` for their procedural variation. Appleby placed MurmurHash3 in the public domain. [Upstream source and dedication](https://github.com/aappleby/smhasher/blob/master/src/MurmurHash3.cpp)

[Fish scales](credit.md#shader-animal-lib-13-fish-scales) · [Agate slice with bands growing inward from a cavity](credit.md#shader-minerals-lib-01-agate-slice-with-bands-growing-inward-from-a-cavity) · [Quartz points lining a geode](credit.md#shader-minerals-lib-02-quartz-points-lining-a-geode) · [Splitting mica sheets](credit.md#shader-minerals-lib-03-splitting-mica-sheets) · [Intergrown pyrite cubes](credit.md#shader-minerals-lib-04-intergrown-pyrite-cubes) · [Porous travertine](credit.md#shader-minerals-lib-05-porous-travertine) · [Interlocking granite grains](credit.md#shader-minerals-lib-06-interlocking-granite-grains) · [Garnet crystals embedded in schist](credit.md#shader-minerals-lib-07-garnet-crystals-embedded-in-schist) · [Fossil fragments in a limestone cut](credit.md#shader-minerals-lib-08-fossil-fragments-in-a-limestone-cut) · [Crossed metal bands in an etched meteorite](credit.md#shader-minerals-lib-09-crossed-metal-bands-in-an-etched-meteorite)


## Jorge Jimenez — Interleaved Gradient Noise

The following 11 standalone studies use Jorge Jimenez’s Interleaved Gradient Noise (`fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715))))`) for low-discrepancy raymarching jitter, presented in *"Next Generation Post Processing in Call of Duty: Advanced Warfare"* (SIGGRAPH 2014). [Presentation slides](http://www.iryoku.com/next-generation-post-processing-in-call-of-duty-advanced-warfare)

[`thermal/lib/04_laminar_to_turbulent_candle_flame.glsl`](credit.md#shader-thermal-lib-04-laminar-to-turbulent-candle-flame) · [`vfx_palette/lib/03_arcane_blink_teleport_burst.glsl`](credit.md#shader-vfx_palette-lib-03-arcane-blink-teleport-burst) · [`vfx_realistic/lib/01_fuel_air_fireball_explosion.glsl`](credit.md#shader-vfx_realistic-lib-01-fuel-air-fireball-explosion) · [`vfx_realistic/lib/03_c4_shockwave_condensation_dome.glsl`](credit.md#shader-vfx_realistic-lib-03-c4-shockwave-condensation-dome) · [`vfx_realistic/lib/04_napalm_ground_fire_wall.glsl`](credit.md#shader-vfx_realistic-lib-04-napalm-ground-fire-wall) · [`vfx_realistic/lib/05_smoke_grenade_volumetric_plume.glsl`](credit.md#shader-vfx_realistic-lib-05-smoke-grenade-volumetric-plume) · [`vfx_realistic/lib/07_artillery_dirt_geyser_impact.glsl`](credit.md#shader-vfx_realistic-lib-07-artillery-dirt-geyser-impact) · [`vfx_realistic/lib/10_phosphorus_airburst_tendrils.glsl`](credit.md#shader-vfx_realistic-lib-10-phosphorus-airburst-tendrils) · [`vfx_realistic/lib/11_bent_duct_smoke.glsl`](credit.md#shader-vfx_realistic-lib-11-bent-duct-smoke) · [`vfx_animated/lib/01_charge_and_release_energy_nova.glsl`](credit.md#shader-vfx_animated-lib-01-charge-and-release-energy-nova) · [`vfx_animated/lib/03_propagating_flame_wave_corridor.glsl`](credit.md#shader-vfx_animated-lib-03-propagating-flame-wave-corridor)

## Mark Jarzynski and Marc Olano — `pcg3d` hash

[`volumes/lib/41_sparse_fog_sun_shaft.glsl`](credit.md#shader-volumes-lib-41-sparse-fog-sun-shaft) uses the `pcg3d` 32-bit integer hash from Mark Jarzynski and Marc Olano, *"Hash Functions for GPU Rendering"*, *Journal of Computer Graphics Techniques* (JCGT), Vol. 9, No. 3, 2020. [JCGT paper and reference code](https://jcgt.org/published/0009/03/02/)

## Additional standalone studies

The per-file records identify the source of each adapted shader helper and link to the applicable notices above.

| Collection | Per-file attributions |
| --- | --- |
| Animal | [14–18](credit.md#shader-animal-lib-14-brittle-star-articulated-ossicles) |
| Ceramics | [11–15](credit.md#shader-ceramics-lib-11-nerikomi-folded-colored-clay) |
| Food | [11–15](credit.md#shader-food-lib-11-romanesco-branching-curds) |
| Granular | [11–15](credit.md#shader-granular-lib-11-binary-grain-segregation-drum) |
| Ice | [12–16](credit.md#shader-ice-lib-12-frost-flowers-on-sea-ice) |
| Metals | [11–15](credit.md#shader-metals-lib-11-dendritic-solidification-front) |
| Minerals | [15–19](credit.md#shader-minerals-lib-15-botryoidal-malachite-shell-cutaway) |
| Optics | [12–16](credit.md#shader-optics-lib-12-axicon-annular-focus) |
| Plants | [18–22](credit.md#shader-plants-lib-18-fern-crozier-unfurling) |
| Textiles | [16–20](credit.md#shader-textiles-lib-16-leno-weave-twisted-warp) |

For terrain studies 38–67, see the [per-shader attributions](credit.md#terrain-studies-3867) for the specific hash, tone-mapping, noise and distance functions used by each scene.

## Non-bundled visual references

The four game VFX collections (`vfx_palette/`, `vfx_stylized/`, `vfx_realistic/`, and `vfx_animated/`) were authored using non-bundled visual moodboard stills generated with ByteDance Seedream v4.5 (`fal-ai/bytedance/seedream/v4.5/text-to-image` via `fal.ai`) strictly as visual look-development inspiration. No generated images, textures, meshes, or model weights are included or distributed in this repository; every shader is standalone procedural GLSL ES 3.00 under the repository’s [MIT License](LICENSE).

Terrain studies 31–32 ([`32_backlit_tree_stand.glsl`](terrain/lib/32_backlit_tree_stand.glsl) and [`33_wet_slate_reed_bank.glsl`](terrain/lib/33_wet_slate_reed_bank.glsl)) draw diagnostic and benchmark method inspiration from 0beqz’s [`realism-effects`](https://github.com/0beqz/realism-effects) (MIT, virtual reflection ray-length hit depth) and SamG-Coder’s [`SmartImposter-WebGPU`](https://github.com/SamG-Coder/SmartImposter-WebGPU) / [`LawnGrass`](https://github.com/SamG-Coder/LawnGrass) (silhouette/sky-gap and motion-shot diagnostics); no external shader code is bundled, and both studies are standalone GLSL ES 3.00 under the repository’s [MIT License](LICENSE).

## Studies 895–1000

The [per-study credits](credit.md#studies-8951000) identify shader helpers covered by the notices above and link to scientific, botanical and wildlife references. These external references informed shape, color and motion. The animations and offline posters are rendered from the procedural GLSL in each collection.
