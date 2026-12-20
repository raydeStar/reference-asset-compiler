"""The game review's coat physics AnimBP: the game's own AnimDynamics coat chains (The Aether Wars,
Tools/CoatPhysics.py) with the recipe's tuning, optionally per chain group.

The game's builder gives every chain the same tuning. A knee-length coat needs its front panels calmer than its
back: on one setting Ennix's front panels rode up a raised thigh to 100-114 degrees from hanging and the left one
swung 25 cm into the wall as he grabbed it, while his back panels needed the freedom to trail in a run (2026-12-19).
With `groups`, the graph is built here from the game's own pieces (the same nodes, chain text and links as its
builder, in the same order), each chain with its group's settings over the shared ones. Without `groups` the game's
builder is called as it is.

chain_tuning() is plain Python and is tested outside Unreal; build() runs inside the editor.
"""
from __future__ import annotations

KEYS = ("cone_deg", "drag", "inertia", "spring", "damping", "acc_clamp")


def chain_group(chain: str) -> str:
    """front_l -> front: a chain's group is its name without the side."""
    return chain.rsplit("_", 1)[0]


def chain_tuning(chains, tuning: dict | None) -> dict[str, dict[str, float]]:
    """{chain: CoatPhysics.anim_dynamics_text keyword arguments}: the shared settings, then the chain's group's."""
    tuning = tuning or {}
    shared = {k: v for k, v in tuning.items() if k in KEYS}
    groups = tuning.get("groups") or {}
    return {chain: {**shared, **groups.get(chain_group(chain), {})} for chain in chains}


def build(mesh, folder: str, name: str, tuning: dict | None):
    """Build the coat AnimBP and set it as the mesh's post-process AnimBP. Returns (chains, AnimBP)."""
    import unreal
    import CoatPhysics as cp

    chains = cp.coat_chains(mesh)
    tuning = tuning or {}
    if not tuning.get("groups"):
        abp = cp.build_anim_dynamics_abp(mesh, folder, name, **tuning)
    else:
        per_chain = chain_tuning(chains, tuning)
        _, local = cp.ref_pose(mesh)
        _, comp = cp.ref_pose(mesh, unreal.AnimPoseSpaces.WORLD)
        abp = cp._new_abp(mesh.get_editor_property("skeleton"), folder, name)
        ed = cp._graph(abp)
        prev, pin = cp._spawn(ed, "input", -1200), "Pose"
        to_component = cp._spawn(ed, "to_component", -900)
        cp._link(prev, pin, to_component, "LocalPose")
        prev, pin = to_component, "ComponentPose"
        for i, (key, chain) in enumerate(chains.items()):
            dynamics = cp._spawn(ed, "anim_dynamics", -600 + 300 * i)
            cp._set_node(dynamics, cp.anim_dynamics_text(chain, local, comp, **per_chain[key]))
            cp._link(prev, pin, dynamics, "ComponentPose")
            prev, pin = dynamics, "Pose"
        to_local = cp._spawn(ed, "to_local", -600 + 300 * len(chains))
        cp._link(prev, pin, to_local, "ComponentPose")
        root = ed.list_nodes_of_class(unreal.AnimGraphNode_Root)[0]
        cp._link(to_local, "Pose", root, "Result")
        abp = cp._finish(abp, ed)
    cp.assign_post_process(mesh, abp)
    return chains, abp
