"""Blender-only gallery tile renderer. Run: blender -b --python render_tile.py -- job.json.
The job names an output PNG and parts: [{stl, color or null, matrix (16 numbers, row-major) or null}].
STL coordinates are millimetres; meshes are neither smoothed nor repaired.
"""
import json
import sys
import bpy
from mathutils import Matrix, Vector

RESOLUTION, SAMPLES = 480, 16


def lin(h):
    return tuple(((int(h[i:i+2], 16) / 255 + 0.055) / 1.055) ** 2.4 for i in (1, 3, 5))


BG = lin('#eef0e7')


def main():
    with open(sys.argv[sys.argv.index('--') + 1]) as stream:
        job = json.load(stream)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 0.001
    scene.unit_settings.length_unit = 'MILLIMETERS'
    points = []
    for part in job['parts']:
        known = set(scene.objects)
        bpy.ops.wm.stl_import(filepath=part['stl'], global_scale=1.0, use_scene_unit=False,
                              forward_axis='Y', up_axis='Z')
        meshes = [obj for obj in scene.objects if obj not in known and obj.type == 'MESH']
        if not meshes or not any(len(obj.data.polygons) for obj in meshes):
            raise ValueError(f'{part["stl"]} contains no triangles')
        material = bpy.data.materials.new('Tile material')
        material.diffuse_color = (*lin(part['color'] or '#bdb7a8'), 1)
        material.use_nodes = True
        shader = material.node_tree.nodes.get('Principled BSDF')
        shader.inputs['Base Color'].default_value = material.diffuse_color
        shader.inputs['Roughness'].default_value = 0.55
        placement = Matrix([part['matrix'][i:i + 4] for i in range(0, 16, 4)]) if part['matrix'] else Matrix.Identity(4)
        for obj in meshes:
            obj.matrix_world = placement
            obj.data.materials.clear()
            obj.data.materials.append(material)
            for polygon in obj.data.polygons:
                polygon.use_smooth = False
            points += [placement @ Vector(corner) for corner in obj.bound_box]
    minimum = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    maximum = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    center = (minimum + maximum) / 2
    extent = (maximum - minimum).length
    if extent <= 0:
        raise ValueError('Input has no spatial extent')
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = SAMPLES
    scene.cycles.use_denoising = True
    scene.render.resolution_x = RESOLUTION
    scene.render.resolution_y = RESOLUTION
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.film_transparent = False
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1
    scene.world = bpy.data.worlds.new('Tile background')
    scene.world.use_nodes = True
    tree = scene.world.node_tree
    # Only camera rays see the cream backdrop; lighting keeps a dim ambient.
    path = tree.nodes.new('ShaderNodeLightPath')
    ambient = tree.nodes.new('ShaderNodeMixRGB')
    ambient.inputs['Color1'].default_value = (0.28, 0.28, 0.27, 1)
    ambient.inputs['Color2'].default_value = (*BG, 1)
    tree.links.new(path.outputs['Is Camera Ray'], ambient.inputs['Fac'])
    tree.links.new(ambient.outputs['Color'], tree.nodes['Background'].inputs['Color'])
    camera_data = bpy.data.cameras.new('Tile camera')
    camera = bpy.data.objects.new('Tile camera', camera_data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera_data.type = 'ORTHO'
    camera_data.clip_start = max(extent * 0.0001, 0.00001)
    camera_data.clip_end = extent * 20
    direction = Vector((1, -1, 0.85)).normalized()
    camera.location = center + direction * extent * 3
    camera.rotation_euler = (-direction).to_track_quat('-Z', 'Y').to_euler()
    rotation = camera.rotation_euler.to_matrix()
    local = [rotation.transposed() @ (p - center) for p in points]
    camera_data.ortho_scale = max(max(p.x for p in local) - min(p.x for p in local),
                                  max(p.y for p in local) - min(p.y for p in local)) * 1.22
    for name, power, size, offset in [
        ('Key', 11, 1.2, (-0.65, 0.8, 1.3)),
        ('Fill', 4, 1.4, (0.9, 0.25, 0.8)),
        ('Rim', 5, 1.0, (0.15, -0.8, -0.5)),
    ]:
        data = bpy.data.lights.new(name, 'AREA')
        data.energy = power * extent * extent
        data.shape = 'DISK'
        data.size = size * extent
        lamp = bpy.data.objects.new(name, data)
        scene.collection.objects.link(lamp)
        lamp.location = center + rotation @ (Vector(offset) * extent)
        lamp.rotation_euler = (center - lamp.location).to_track_quat('-Z', 'Y').to_euler()
    scene.render.filepath = job['output']
    bpy.ops.render.render(write_still=True)


if __name__ == '__main__':
    main()
