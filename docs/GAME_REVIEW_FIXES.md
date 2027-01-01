# Game review: what you see and what to do

*Type: how-to*

For whoever runs the review road, person or agent. Each fault below was found once the hard way. Start from what is on
screen, do what the row says, and prove it with a before/after picture. The road itself is
[GAME_REVIEW.md](GAME_REVIEW.md); the stories behind the rows are in [DECISIONS.md](DECISIONS.md).

## The routine

1. Build with one command. Copy the recipe to a new file with a new `version`; never build over a version someone has seen.

   ```powershell
   .\scripts\run_game_review.ps1 -Recipe .\work\<asset>\game-review-v2.json -OutputDirectory .\work\<asset>\attempt02 -Compare .\work\<asset>\attempt01
   ```

2. Read the yellow `LOOK AT` lines. Each names a picture, the fault marked in red, and the fix. No line means the
   faults in the first table were looked for and not found. It says nothing about taste. Then open
   `04d-bend-check/bend-check.jpg`: the character in eight bends, before Unreal has started. `-Through export` stops there.
3. Open `07-closeups/closeups.jpg` and `compare.jpg` and look. Then use the table.
4. Change **one** recipe setting, rebuild as the next version, compare again.
5. Show the artist the before/after. They decide. A passing check is never their approval.

If only looks changed, add `-ReuseFrom <last attempt>`: minutes instead of a full build. When the command refuses to
reuse an attempt it says which setting differs; build in full then.

## Faults the road finds by itself

| The road says | On screen | Do |
|---|---|---|
| `holes` | Dark flecks or gaps in cloth, in the game and not in Blender | Add the named material to `two_sided_materials`. Do not delete what shows through. |
| `These limbs moved no part of the mesh` (step `02b-bind` stops) | Nothing is built | The source mesh has holes the step could not close. Close them there; last resort `bind.method`: `rig`. |
| `poke_through` | A limb stands outside its cloth in a bend: a knee through an apron | In a stride or sitting: `bind.leg_split_cm`: 7. Otherwise check that `bind.layer_follow_mm` is 20, the default. |
| `torn`, arms | The side of the body goes up with the arm like a bat's wing, in long spikes | `bind.sleeve_hold_cm`: 9; with bare forearms also `bind.upperarm_reach_cm`: 9 |
| `torn`, legs | Trousers stretched between the legs in a wide step | Often hidden: compare the sheet before changing anything. |
| `opened` | A cuff or hem stands away from the piece it lay on, and the inside shows | At the elbow: rebuild without `-ReuseFrom` (fixed 2026-12-23). Elsewhere: check `bind.layer_follow_mm`, or join the pieces in the model. |
| `mouth_ink` | Black spikes instead of teeth when the character talks | Remove `"clear_face_ink": false`, or rebuild without `-ReuseFrom`. |

## Faults to look for

| On screen | Cause | Recipe setting |
|---|---|---|
| Coat side fans out when the arms rise | The arm hangs against the coat in the bind pose, so the coat follows it | `bind.sleeve_hold_cm`: 9 |
| A short or rolled sleeve opens at the elbow when the arm bends | The sleeve stayed with the upper arm while its cuff went with the forearm | Rebuild. The road keeps such a sleeve bending since 2026-12-23; `limb_enclosure.sleeve_ends_at_the_elbow` in the bind receipt is above 0 |
| Skirt kicks up or flares on a climbing wall | The spring skirt does not know the wall | An Aether Coat review with `RAC_COAT_WALL_FLARE` 0 ([V11 coat and speed review](GAME_REVIEW.md#v11-coat-and-speed-review)) |
| Under layer comes through the outer one | Layers follow different bones | `bind.layer_follow_mm`: 20 is the default; check it is not 0 |
| A knee comes through the middle of an apron or skirt with each stride | Each half of the cloth is partly tied to the other leg | `bind.leg_split_cm`: 7 |
| Palms face the wrong way on the glider, or the bar misses the fists | The glide was fitted to another body | Leave `unreal.glider_grip` on; check `bar_measured` is true on both sides in `06-unreal/import.json` |
| Head sinks into the collar looking up, legs bend at mid-thigh, elbow bends in the forearm | The joint is not where a body has it | Set GNM up so `body_fit` runs, then look at `02-landmarks/body/body-fit.png` ([BODY_FIT.md](BODY_FIT.md)) |
| Hands miss the wall or ledge | Another body's reach | `unreal.climb_reach`: `"auto"` |
| Cloth is the wrong colour, trims are right | | `material_look` with `cloth_tint` (below) |
| The outfit or build is not the drawing's: belt, hem, folds, trims, proportions | The generated model drifted from its concept | Not a recipe setting. `rac match-artwork` on the character GLB, before rigging ([MATCH_ARTWORK.md](MATCH_ARTWORK.md)) |
| Face, neck or ears glow red where light meets shadow | The skin profile holds the engine's starting values, so red light spreads across the whole head | Rebuild. Since 2026-12-23 the import writes measured skin into the profile. `skin_look.scatter` below 1 only hides it |
| Pale, blurred eyes without pupils in the game, sharp ones in Blender | Unreal streamed in a tiny copy of the eye texture | Rebuild from `06-unreal`. Since 2026-12-31 the import keeps eye textures whole (about 4 MB) |
| Trouser knees stick out sideways over the boots, on a character with a long coat | The knee bags out further than `coat.leg_clearance_m`, so the coat's bones carried it | Rebuild from `04-finish`. Since 2026-12-31 a whole sheet is coat or trousers (`sheets_all_coat`, `sheets_all_legs` in `*.coat.json`; expect at least one of each). Both 0: coat and trousers are joined under the belt, raise `leg_clearance_m` |
| A dark crack between collar and neck when the head turns | The neck follows the head, the shirt the chest | Rebuild from `04-finish`. Since 2026-12-31 the collar moves with the neck for 3 cm from the seam (`collar` in the finish log counts the points) |
| Every expression on `face.jpg` looks like idle | The game's face keeps an expression of its own (the portrait Ennix's smile) | Rebuild from `07-closeups`. The review now compares the mesh with what it asked for and sets the shapes itself (`set_by_review` in `done.json`). The game's own table still has to be set when the head is installed |
| A hard orange patch of skin beside the ear, under the sideburn | The painter carried the temple's skin onto the hair's surface, and the hair's settings light it | Rebuild from `05-export`. Since 2026-12-31 the export finds it by the character's own skin colour and gives it the face's finish (`skin_on_hair_share` in `textures.json`) |
| Cloth shines like satin in torchlight | Cloth without a `specular` of its own takes Unreal's 0.5 | `"material_look": {"Outfit": {"specular": 0.12}}`. Metal buttons keep their shine. A skirt that goes pale only where it swings up into a lamp is the room's light: film it with `viewmode unlit` before changing the paint |
| Everything is flat grey, once | Shaders were still compiling | Nothing. Take the picture again |

**Recolouring cloth.** `cloth_tint` moves grey and blue cloth and leaves gold, leather and teal detail alone. `tint` is
red, green, blue per unit of brightness; `amount` is how far to go. This is Ennix's navy coat:

```json
"material_look": {
  "Coat repaired cloth": {"cloth_tint": {"amount": 0.75, "tint": [0.224, 0.7, 2.03]}},
  "Ennix collar serge": {"cloth_tint": {"amount": 0.75, "tint": [0.224, 0.7, 2.03]}}
}
```

Judge a colour in a dark level and a bright one: the same coat reads navy by torchlight and royal blue in daylight.

## Install it

Only when the artist has asked for it: this changes the character people play. Close the game and the editor first.

```powershell
.\scripts\install_game_review.ps1 -Review .\work\<asset>\attempt02 -Mode install
```

It backs up the player Blueprint, installs, reads everything back in a fresh process, and puts the backup back if
anything did not stick. `-Mode verify` reads only. `-Mode undo` restores the player from before the install. Keep the
review's `/Game/RAC/GameReview/<Name>/<Version>` folder: the game now plays from it.

Then run the game's own test suite. A new body moves the hands, and Ennix's first install missed a low urn the old hero
hit. `-Set melee_trace_radius=90` on the install widened his strike; the number is his, so measure yours.

### When the game's hero has a move set of his own

`install_game_review.ps1` puts on what the review made. A game that has gone further since has moves, a grip and scenes
fitted to the old body, and a plain swap breaks them. Ennix (2026-12-31) needed each of these made again for the new
body, in a new folder, with the old ones left in place:

1. **Moves and montages.** Retarget the hero's current clips, not the stock ones, and compare the strike times.
2. **Grip.** Measure the new palms: where the handle sits, which way it points and how far each finger bends. Look for
   every place the code uses the old hand, aiming included.
3. **Soles** for the foot planting.
4. **Scenes that hold him.** Solve the performance again so hands and feet stay on the old marks.
5. **Clearance.** Count the frames where a blade goes through him, old body first. Ennix's fringe and wider coat needed a
   guard tilted forward and arms opened a few degrees.
6. **Checks that look for the old file's name.**

Film the old hero before touching anything, keep both files the install changes, and test the way back before you
need it.

## When the table has no row

Do not guess at the mesh. Find which part is guilty, then why.

1. **Hide one material at a time** in the game and photograph it (`show_material_section` on the mesh component). The
   part that makes the fault vanish is involved. It may still be innocent: Ennix's flecks vanished with the ink, and
   the shirt was at fault.
2. **Does Blender show it?** If not, compare what each one skips or adds: one-sided faces, influences per vertex, morphs.
   The mesh is probably fine.
3. **Is it there in the rest pose?** If yes, stop looking at weights and animation.
4. **Is it there with lighting off** (`viewmode unlit`)? If yes, it is not a shadow.
5. Reproduce it in Blender before fixing it. A cause you cannot reproduce is a guess.
6. Fix the step that made the fault, add a test, add a row here, and record it in [DECISIONS.md](DECISIONS.md).

Never edit an installed or approved asset by hand to hide a fault. The next build brings it back.
