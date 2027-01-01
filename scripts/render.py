"""Blender-only renderer. Run: blender -b --python render.py -- model.stl output_dir.
Contact-sheet order (left to right): iso/front/right; top/bottom/empty.
STL coordinates are interpreted as millimetres without rescaling the mesh.
"""
from __future__ import annotations
import argparse
from array import array
import json
from pathlib import Path
import sys
import bpy
from mathutils import Vector


def linear(colour):
    return tuple(((int(colour[i:i + 2], 16) / 255 + 0.055) / 1.055) ** 2.4 for i in (1, 3, 5))


# The same look as the gallery tiles and the page: a warm neutral part on the page's cream.
BACKDROP_HEX = '#f1ece4'
PART, BACKDROP = linear('#bdb7a8'), linear(BACKDROP_HEX)


def arguments():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--resolution', type=int, default=640)
    parser.add_argument('--samples', type=int, default=16)
    parser.add_argument('--save-blend', action='store_true')
    args = parser.parse_args(argv)
    if args.resolution < 64 or args.samples < 1:
        parser.error('resolution must be >=64 and samples >=1')
    return args


def contact_sheet(paths, destination, size):
    width, height = size * 3, size * 2
    # Pixels of an 8-bit image are display values, so the empty cell is filled with the backdrop as written, not linearised.
    canvas = array('f', [*(int(BACKDROP_HEX[i:i + 2], 16) / 255 for i in (1, 3, 5)), 1.0]) * (width * height)
    for index, path in enumerate(paths):
        image = bpy.data.images.load(str(path), check_existing=False)
        pixels = array('f', [0.0]) * (size * size * 4)
        image.pixels.foreach_get(pixels)
        col, row = index % 3, 1 - index // 3
        for y in range(size):
            source = y * size * 4
            target = ((row * size + y) * width + col * size) * 4
            canvas[target:target + size * 4] = pixels[source:source + size * 4]
        bpy.data.images.remove(image)
    sheet = bpy.data.images.new('Contact sheet', width=width, height=height)
    sheet.pixels.foreach_set(canvas)
    sheet.filepath_raw = str(destination)
    sheet.file_format = 'PNG'
    sheet.save()
    bpy.data.images.remove(sheet)


def main():
    args = arguments()
    source = args.input.expanduser().resolve(strict=True)
    output = args.output.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 0.001
    scene.unit_settings.length_unit = 'MILLIMETERS'
    bpy.ops.wm.stl_import(filepath=str(source), global_scale=1.0, use_scene_unit=False,
                          forward_axis='Y', up_axis='Z')
    meshes = [obj for obj in scene.objects if obj.type == 'MESH']
    if not meshes or not any(len(obj.data.polygons) for obj in meshes):
        raise ValueError('Input STL contains no triangles')
    points = [obj.matrix_world @ Vector(corner) for obj in meshes for corner in obj.bound_box]
    minimum = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    maximum = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    center = (minimum + maximum) / 2
    extent = (maximum - minimum).length
    if extent <= 0:
        raise ValueError('Input STL has no spatial extent')
    material = bpy.data.materials.new('Inspection material')
    material.diffuse_color = (*PART, 1)
    material.use_nodes = True
    shader = material.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = material.diffuse_color
    shader.inputs['Roughness'].default_value = 0.55
    for obj in meshes:
        obj.data.materials.clear()
        obj.data.materials.append(material)
        # Flat shading preserves the supplied triangulation; no smoothing or
        # geometry modifiers are introduced by the inspection renderer.
        for polygon in obj.data.polygons:
            polygon.use_smooth = False
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = args.samples
    scene.cycles.use_denoising = True
    scene.render.resolution_x = args.resolution
    scene.render.resolution_y = args.resolution
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.film_transparent = False
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1
    scene.world = bpy.data.worlds.new('Inspection background')
    scene.world.use_nodes = True
    tree = scene.world.node_tree
    # Only camera rays see the cream backdrop; lighting keeps a dim ambient.
    path = tree.nodes.new('ShaderNodeLightPath')
    ambient = tree.nodes.new('ShaderNodeMixRGB')
    ambient.inputs['Color1'].default_value = (0.28, 0.28, 0.27, 1)
    ambient.inputs['Color2'].default_value = (*BACKDROP, 1)
    tree.links.new(path.outputs['Is Camera Ray'], ambient.inputs['Fac'])
    tree.links.new(ambient.outputs['Color'], tree.nodes['Background'].inputs['Color'])
    camera_data = bpy.data.cameras.new('Inspection camera')
    camera = bpy.data.objects.new('Inspection camera', camera_data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera_data.type = 'ORTHO'
    camera_data.clip_start = max(extent * 0.0001, 0.00001)
    camera_data.clip_end = extent * 20
    lamps = []
    for name, power, size, offset in [
        ('Key', 11, 1.2, (-0.65, 0.8, 1.3)),
        ('Fill', 4, 1.4, (0.9, 0.25, 0.8)),
        ('Rim', 5, 1.0, (0.15, -0.8, -0.5)),
    ]:
        data = bpy.data.lights.new(name, 'AREA')
        data.energy = power * extent * extent
        data.shape = 'DISK'
        data.size = size * extent
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        lamps.append((obj, Vector(offset)))
    views = [('iso', (1, -1, 0.85)), ('front', (0, -1, 0)),
             ('right', (1, 0, 0)), ('top', (0, 0, 1)), ('bottom', (0, 0, -1))]
    paths = []
    metadata = {'source': str(source), 'units': 'mm', 'renderer': 'Cycles CPU', 'blender_version': bpy.app.version_string,
                'bounds_mm': {'min': list(minimum), 'max': list(maximum)},
                'dimensions_mm': list(maximum - minimum), 'views': [],
                'contact_sheet_layout': [['iso', 'front', 'right'], ['top', 'bottom', None]]}
    for name, direction in views:
        direction = Vector(direction).normalized()
        camera.location = center + direction * extent * 3
        camera.rotation_euler = (-direction).to_track_quat('-Z', 'Y').to_euler()
        rotation = camera.rotation_euler.to_matrix()
        local = [rotation.transposed() @ (p - center) for p in points]
        camera_data.ortho_scale = max(max(p.x for p in local) - min(p.x for p in local),
                                      max(p.y for p in local) - min(p.y for p in local)) * 1.22
        for lamp, offset in lamps:
            lamp.location = center + rotation @ (offset * extent)
            lamp.rotation_euler = (center - lamp.location).to_track_quat('-Z', 'Y').to_euler()
        path = output / f'{name}.png'
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        paths.append(path)
        metadata['views'].append({'name': name, 'image': path.name,
                                  'camera_location_mm': list(camera.location),
                                  'ortho_scale_mm': camera_data.ortho_scale})
    contact_sheet(paths, output / 'contact-sheet.png', args.resolution)
    (output / 'render.json').write_text(json.dumps(metadata, indent=2) + '\n')
    if args.save_blend:
        bpy.ops.wm.save_as_mainfile(filepath=str(output / 'inspection.blend'))
    print(f'RENDER_COMPLETE {output}')


if __name__ == '__main__':
    main()
