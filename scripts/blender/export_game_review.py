"""Game review step 5: the finished blend as a centimetre FBX for Unreal, and its textures by material slot.

blender -b <game.blend> --python export_game_review.py -- <job.json>

Unreal works in centimetres. The 100x goes into the bones and vertices themselves (unit scale 0.01, objects scaled
100 and applied): a scale left on the armature node is reset by retargeted animation, and Remora shrank to 1 cm in
every clip. Axes and bone axes match rig_from_landmarks.py and manny_axes.py (forward -Y, up Z, primary bone Y).
Vertex colours go as LINEAR so the scatter mask arrives as written. glTF vertex colour that paints a material is
baked into its texture or base factor first (vertex_paint_export.py). A `rac face-rig` head then gets the game's
MakeHuman names and carries its mouth colour in that layer (face_rig_export.py; report <fbx>.face.json).

<textures>/textures.json: per material, base colour / roughness / metallic / normal / alpha files and constants, and
the base colour's mean linear luminance (a look can scale specular by base brightness against it).
"""
import json
import re
import sys
from pathlib import Path

import bpy
import numpy as np

job = json.loads(Path(sys.argv[sys.argv.index('--') + 1]).read_text(encoding='utf-8'))
sys.path.insert(0, str(Path(job['repo_root']) / 'src'))
from reference_asset_compiler.game_review import shape_owner_name  # noqa: E402

fbx, tex = Path(job['paths']['fbx']), Path(job['paths']['textures'])
fbx.parent.mkdir(parents=True, exist_ok=True)
tex.mkdir(parents=True, exist_ok=True)
def linked_image(socket):
    for link in socket.links:
        node = link.from_node
        while node.type != 'TEX_IMAGE' and node.inputs and any(i.links for i in node.inputs):
            node = next(i for i in node.inputs if i.links).links[0].from_node
        if node.type == 'TEX_IMAGE' and node.image:
            return node.image
    return None


SAVED = set()


def save(image, name, direct=False):
    """A PNG named after the slot. Slot names may carry | ( ) and spaces (rac face-rig's do), which Windows and
    Unreal asset names refuse, so the file takes a safe form and textures.json keeps the slot name as its key.
    direct: write this image itself (one made here, whose pixels a copy may not carry)."""
    stem = re.sub(r'[^0-9A-Za-z_-]+', '_', name).strip('_')
    while stem.lower() in SAVED:
        stem += '_'
    SAVED.add(stem.lower())
    path = tex / f'{stem}.png'
    if direct:
        image.filepath_raw = str(path)
        image.file_format = 'PNG'
        image.save()
        return path.name
    copy = image.copy()
    copy.filepath_raw = str(path)
    copy.file_format = 'PNG'
    copy.save()
    bpy.data.images.remove(copy)
    return path.name


sys.path.insert(0, str(Path(__file__).resolve().parent))
from vertex_paint_export import bake_vertex_paint  # noqa: E402

# glTF vertex colour that paints a material goes into its texture or base factor first: the FBX's one colour layer
# is the scatter mask (vertex_paint_export.py; report <fbx>.paint.json).
rig = job.get('face_rig') or {}
vertex_skin = set(job.get('vertex_skin_materials', []))
paint_overrides, paint_report = bake_vertex_paint(
    [o for o in bpy.data.objects if o.type == 'MESH'],
    set(rig.get('teeth_materials', [])) | set(rig.get('tongue_materials', [])) | vertex_skin, linked_image, save)
Path(str(fbx) + '.paint.json').write_text(json.dumps(paint_report, indent=1), encoding='utf-8')
face_report = None
if job.get('face_rig'):      # a rac face-rig head: the game's names, and the mouth's colour in the one colour layer
    from face_rig_export import add_aliases, bake_rest, carry_mouth_colour  # noqa: E402
    head = max((o for o in bpy.data.objects if o.type == 'MESH' and o.data.shape_keys),
               key=lambda o: len(o.data.shape_keys.key_blocks))
    face_report = {'aliases': add_aliases(head, job.get('face_aliases') or {}, set(job['face_rig']['controls'])),
                   'rest': bake_rest(head, job['face_rig'].get('export_rest') or {}),
                   'no_equivalent': job['face_rig'].get('aliases_missing', {}),
                   'mouth_colour': carry_mouth_colour(
                       head, job['face_rig']['teeth_materials'] + job['face_rig'].get('tongue_materials', []),
                       skin_materials=vertex_skin)}
    if vertex_skin and not face_report['mouth_colour']['carried']:
        raise ValueError('Missing vertex colour for vertex_skin_materials')
    Path(str(fbx) + '.face.json').write_text(json.dumps(face_report, indent=1), encoding='utf-8')
# Unreal strips the blend shape's name (the mesh data's) from the front of every morph that starts with it
shape_owners = {}
for o in bpy.data.objects:
    if o.type == 'MESH' and o.data.shape_keys:
        owner = shape_owner_name(o.data.name, [k.name for k in o.data.shape_keys.key_blocks[1:]])
        if owner != o.data.name:
            shape_owners[o.data.name] = owner
            o.data.name = owner
Path(str(fbx) + '.shapes.json').write_text(json.dumps({'renamed_shape_owners': shape_owners}, indent=1),
                                           encoding='utf-8')
bpy.ops.object.select_all(action='DESELECT')
for o in bpy.data.objects:
    if o.type in ('ARMATURE', 'MESH'):
        o.select_set(True)
bpy.context.scene.unit_settings.scale_length = 0.01
bpy.context.view_layer.objects.active = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
for o in bpy.context.selected_objects:
    if o.parent is None:
        o.scale = (100, 100, 100)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
bpy.ops.export_scene.fbx(
    filepath=str(fbx.resolve()), use_selection=True, path_mode='RELATIVE', embed_textures=False,
    apply_scale_options='FBX_SCALE_ALL', axis_forward='-Y', axis_up='Z', global_scale=1.0,
    apply_unit_scale=True, bake_anim=False, add_leaf_bones=False,
    object_types={'ARMATURE', 'MESH'}, use_armature_deform_only=False,
    primary_bone_axis='Y', secondary_bone_axis='X', mesh_smooth_type='FACE', colors_type='LINEAR')


def mean_linear_luminance(image):
    px = np.empty(image.size[0] * image.size[1] * image.channels, np.float32)
    image.pixels.foreach_get(px)
    px = px.reshape(-1, image.channels)[:, :3]
    if not image.is_float and image.colorspace_settings.name == 'sRGB':      # byte images come back encoded
        px = np.where(px <= 0.04045, px / 12.92, ((px + 0.055) / 1.055) ** 2.4)
    return float((px @ np.array([0.2126, 0.7152, 0.0722], np.float32)).mean())


def colour_factor(socket):
    """A colour socket's constant: its own value, an RGB node's, or the unlinked colour of a Mix node (the glTF
    importer multiplies baseColorFactor by COLOR_0 that way, leaving the socket's own value at Blender's 0.8 grey)."""
    value = list(socket.default_value)
    if socket.links:
        source = socket.links[0].from_node
        if source.type in ('ATTRIBUTE', 'VERTEX_COLOR'):      # the colour alone: a white factor (glTF's default)
            value = [1.0, 1.0, 1.0, value[3]]
        elif source.type == 'RGB':
            value = list(source.outputs[0].default_value)
        elif source.type == 'MIX':
            free = [i for i in source.inputs if i.enabled and i.type == 'RGBA' and not i.links]
            if free:
                value = list(free[0].default_value)
    return value


def unlit_entry(m):
    """A glTF unlit material (KHR_materials_unlit; rac portrait-finish's ink outline) as Blender imports it: no
    Principled BSDF, its colour on a Background or Emission shader. None for anything else."""
    shader = next((n for n in m.node_tree.nodes if n.type in ('BACKGROUND', 'EMISSION')), None)
    if shader is None:
        return None
    socket = shader.inputs['Color']
    entry = {'unlit': True, 'roughness': 1.0, 'metallic': 0.0, 'base_factor': colour_factor(socket)}
    image = linked_image(socket)
    if image:
        entry['base'] = save(image, f"{m.name.replace('.', '_')}__base")
    return entry



def two_sided(m):
    """glTF doubleSided, as Blender's importer keeps it, or the recipe's two_sided_materials."""
    return not m.use_backface_culling or m.name in job.get('two_sided_materials', ())


out = {}
for m in bpy.data.materials:
    if not m.node_tree:
        continue
    bsdf = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if not bsdf:
        unlit = unlit_entry(m) if m.users else None
        if unlit:
            out[m.name.replace('.', '_')] = dict(unlit, two_sided=two_sided(m))
        continue
    key = m.name.replace('.', '_')
    entry = {'roughness': bsdf.inputs['Roughness'].default_value, 'metallic': bsdf.inputs['Metallic'].default_value,
             'base_factor': colour_factor(bsdf.inputs['Base Color']),
             'two_sided': two_sided(m)}
    if m.name in vertex_skin:
        entry['vertex_skin'] = True
    for role, socket in (('base', 'Base Color'), ('rough', 'Roughness'), ('metal', 'Metallic'),
                         ('normal', 'Normal'), ('alpha', 'Alpha')):
        image = linked_image(bsdf.inputs[socket])
        if role == 'base' and 'base' in paint_overrides.get(m.name, {}):
            continue      # the painted copy replaces it
        if image:
            entry[role] = save(image, f'{key}__{role}')
            if role == 'base':
                entry['base_mean_linear'] = round(mean_linear_luminance(image), 5)
    paint = {k: v for k, v in paint_overrides.get(m.name, {}).items() if not k.startswith('_')}
    if paint:      # the vertex paint baked into the texture, or its mean as the factor
        entry.update(paint, vertex_paint=paint_report[m.name]['paint'])
        if '_image' in paint_overrides[m.name]:
            entry['base_mean_linear'] = round(mean_linear_luminance(paint_overrides[m.name]['_image']), 5)
    out[key] = entry


def hair_flow_needed():
    looks = [job['hair_look']] + [look.get('hair', {}) for look in job['looks'].values()]
    looks += [settings for look in job['looks'].values() for settings in look.values()]
    return any(look.get('shading') == 'hair' for look in looks)


def bake_hair_flow(material_name, key):
    """Which way the hair runs, as a tangent-space flow map for Unreal's hair shading model.

    The hair is a shell, not strands, and its UV atlas is hundreds of small charts, so the flow is worked out on
    the mesh: outward and down from the crown across the surface, smoothed over neighbours, then written per face
    corner in the UV tangent frame (MikkTSpace, as Unreal rebuilds it) and baked into the hair's own UV layout.
    """
    import bmesh
    sys.path.insert(0, str(Path(job['repo_root']) / 'src'))
    src = next(o for o in bpy.data.objects if o.type == 'MESH')
    obj = src.copy()
    obj.data = src.data.copy()
    obj.modifiers.clear()
    bpy.context.scene.collection.objects.link(obj)
    if obj.data.shape_keys:
        obj.shape_key_clear()
    index = [m.name for m in obj.data.materials].index(material_name)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.material_index != index], context='FACES')
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context='VERTS')
    bm.to_mesh(obj.data)
    bm.free()
    me = obj.data
    n = len(me.vertices)
    co = np.array([v.co[:] for v in me.vertices])
    normal = np.array([v.normal[:] for v in me.vertices])
    crown = np.array([co[:, 0].mean(), co[:, 1].mean(), co[:, 2].max()])
    down = np.array([0.0, 0.0, -1.0])

    def tangential(vectors):
        v = vectors - (vectors * normal).sum(1, keepdims=True) * normal
        length = np.linalg.norm(v, axis=1, keepdims=True)
        return v, length

    flow, length = tangential(co - crown)
    fallback, _ = tangential(np.broadcast_to(down, co.shape).copy())
    flow = np.where(length > 1e-6, flow, fallback)
    edges = np.array([e.vertices[:] for e in me.edges])
    for _ in range(6):      # smooth over neighbours: a parting and the braid crossings stay soft, not torn
        total = flow.copy()
        np.add.at(total, edges[:, 0], flow[edges[:, 1]])
        np.add.at(total, edges[:, 1], flow[edges[:, 0]])
        flow, length = tangential(total)
        flow = flow / np.maximum(length, 1e-9)
    me.calc_tangents()
    loops = len(me.loops)
    tangent = np.empty(loops * 3)
    me.loops.foreach_get('tangent', tangent)
    bitangent = np.empty(loops * 3)
    me.loops.foreach_get('bitangent', bitangent)
    vertex = np.empty(loops, int)
    me.loops.foreach_get('vertex_index', vertex)
    f = flow[vertex]
    x = (f * tangent.reshape(-1, 3)).sum(1)
    y = (f * bitangent.reshape(-1, 3)).sum(1)
    scale = np.maximum(np.hypot(x, y), 1e-9)
    colour = np.c_[0.5 + 0.5 * x / scale, 0.5 + 0.5 * y / scale, np.full(loops, 0.5), np.ones(loops)]
    attr = me.color_attributes.new('HairFlow', 'FLOAT_COLOR', 'CORNER')
    attr.data.foreach_set('color', colour.astype(np.float32).ravel())
    size = next((n.image.size[0] for m in bpy.data.materials if m.name == material_name and m.node_tree
                 for n in m.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image), 2048)
    image = bpy.data.images.new(f'{key}__flow', size, size, alpha=False, float_buffer=True)
    image.colorspace_settings.name = 'Non-Color'
    bake = bpy.data.materials.new('FlowBake')
    bake.use_nodes = True
    nodes = bake.node_tree.nodes
    nodes.clear()
    attribute = nodes.new('ShaderNodeAttribute')
    attribute.attribute_name = 'HairFlow'
    emission = nodes.new('ShaderNodeEmission')
    output = nodes.new('ShaderNodeOutputMaterial')
    bake.node_tree.links.new(attribute.outputs['Color'], emission.inputs['Color'])
    bake.node_tree.links.new(emission.outputs['Emission'], output.inputs['Surface'])
    target = nodes.new('ShaderNodeTexImage')
    target.image = image
    nodes.active = target
    me.materials.clear()
    me.materials.append(bake)
    for p in me.polygons:
        p.material_index = 0
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 1
    scene.view_settings.view_transform = 'Standard'
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.bake(type='EMIT', margin=8, use_clear=True)
    path = tex / f"{re.sub(r'[^0-9A-Za-z_-]+', '_', key).strip('_')}__flow.png"
    image.filepath_raw = str(path)
    image.file_format = 'PNG'
    image.save()
    return path.name, {'vertices': n, 'crown': [round(float(c), 4) for c in crown]}


if hair_flow_needed():
    sys.path.insert(0, str(Path(job['repo_root']) / 'src'))
    from reference_asset_compiler.game_review import is_hair  # noqa: E402
    for m in list(bpy.data.materials):
        key = m.name.replace('.', '_')
        if key in out and out[key].get('base') and is_hair(m.name, job):
            out[key]['flow'], out[key]['flow_report'] = bake_hair_flow(m.name, key)


def skin_on_hair():
    """Skin painted past the hairline, onto the hair's own surface, gets the face's finish (hair_skin.py)."""
    sys.path.insert(0, str(Path(job['repo_root']) / 'src'))
    from reference_asset_compiler import hair_skin
    from reference_asset_compiler.game_review import is_hair

    def pixels(name):
        image = bpy.data.images.load(str(tex / name), check_existing=False)
        values = np.empty(len(image.pixels), np.float32)
        image.pixels.foreach_get(values)
        return image, values.reshape(image.size[1], image.size[0], -1)

    skins = [out[k]['base'] for k in (n.replace('.', '_') for n in job.get('skin_materials', ()))
             if k in out and out[k].get('base')]
    hairs = [m.name.replace('.', '_') for m in bpy.data.materials if is_hair(m.name, job)]
    if not skins:
        return
    colour = hair_skin.typical(pixels(skins[0])[1][..., :3])
    for key in hairs:
        if key not in out or not out[key].get('base'):
            continue
        image, values = pixels(out[key]['base'])
        fixed, share = hair_skin.match_skin(values[..., :3], colour, job['skin_look'], job['hair_look'])
        if share <= 0:
            continue
        values[..., :3] = fixed
        image.pixels.foreach_set(values.ravel())
        image.filepath_raw = str(tex / out[key]['base'])
        image.file_format = 'PNG'
        image.save()
        out[key]['skin_on_hair_share'] = round(share, 6)


skin_on_hair()
(tex / 'textures.json').write_text(json.dumps(out, indent=1), encoding='utf-8')
print('GAME_REVIEW_EXPORT', fbx, len(out), 'materials')
