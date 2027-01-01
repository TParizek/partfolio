import cadquery as cq


def check(parts, params):
    plate = parts['plate']
    z = params['height'] / 2
    if plate.isInside(cq.Vector(0, 0, z), 1e-6):
        raise ValueError('Central through-hole is obstructed.')
    if not plate.isInside(cq.Vector(params['width'] / 3, 0, z), 1e-6):
        raise ValueError('Plate body is missing at the material probe.')
    return ['Central bore is empty at mid-height', 'Plate body contains the off-axis material probe']
