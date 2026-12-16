# Shader provenance

Gökay Aydoğan, [GLSL Studies](https://github.com/gokayfem/glsl-studies/tree/fbd8580b87b6b29578f3a4a0f9249128a7de64c9).
See the [MIT license](LICENSE), [third-party notices](THIRD_PARTY_NOTICES.md)
including David Hoskins' hash, and the [upstream per-file credits](https://github.com/gokayfem/glsl-studies/blob/fbd8580b87b6b29578f3a4a0f9249128a7de64c9/credit.md).

| Bundled file | Source path at the pinned revision |
| --- | --- |
| materials.glsl | materials/lib/00_common.glsl |
| sculpt.glsl | sculpt/lib/00_common.glsl |
| 15_leather.glsl | materials/lib/15_leather.glsl |
| 10_weave.glsl | sculpt/lib/10_weave.glsl |
| 07_endgrain.glsl | materials/lib/07_endgrain.glsl |

RAC provides the grain, weave and wood compute wrappers. The remaining
compute programs adapt surface fields for offline sampling.

| Adaptation | Upstream source |
| --- | --- |
| wear.comp | wear/lib/01_directional_scuff_scratches.glsl and wear/lib/02_contact_wear_on_handled_high_spots.glsl |
| skin.comp | skin/lib/01_skin_microrelief_and_pores.glsl |
| concrete.comp | urban/lib/02_board_formed_architectural_concrete.glsl |
