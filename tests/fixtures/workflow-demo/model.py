"""Demonstration geometry, not a user-specified or print-qualified part."""
import cadquery as cq


def build(params):
    width, depth, height, bore = (params[key] for key in ('width', 'depth', 'height', 'bore'))
    if min(width, depth, height, bore) <= 0 or bore >= min(width, depth):
        raise ValueError('Positive dimensions and a bore smaller than the plate are required.')
    plate = cq.Workplane('XY').box(width, depth, height, centered=(True, True, False))
    plate = plate.faces('>Z').workplane().hole(bore)
    return {'plate': plate}
