"""
Check a simple planetary gear set (sun, equal planets, fixed ring, carrier output).

    python gear_check.py 12 18 48 3 1.0
    (sun teeth, planet teeth, ring teeth, number of planets, module in mm)

The assistant calls this instead of doing gear arithmetic itself.
"""

import math
import sys


def check_planetary(z_sun: int, z_planet: int, z_ring: int,
                    n_planets: int, module: float) -> dict:
    errors = []
    if z_ring != z_sun + 2 * z_planet:
        errors.append(f"Not concentric: ring must have sun + 2*planet = "
                      f"{z_sun + 2 * z_planet} teeth, got {z_ring}")
    if (z_sun + z_ring) % n_planets != 0:
        errors.append(f"Planets cannot be equally spaced: (sun + ring) / planets "
                      f"= {(z_sun + z_ring) / n_planets:.2f}, must be a whole number")

    center_distance = module * (z_sun + z_planet) / 2
    # Neighbouring planets must not touch: compare their spacing with tip diameter
    planet_spacing = 2 * center_distance * math.sin(math.pi / n_planets)
    planet_tip_diameter = module * (z_planet + 2)
    if planet_spacing <= planet_tip_diameter:
        errors.append(f"Planets collide: spacing {planet_spacing:.2f} mm "
                      f"<= planet tip diameter {planet_tip_diameter:.2f} mm")

    return {
        "valid": not errors,
        "errors": errors,
        "ratio_carrier_output": 1 + z_ring / z_sun,
        "pitch_diameters_mm": {"sun": module * z_sun,
                               "planet": module * z_planet,
                               "ring": module * z_ring},
        "center_distance_mm": center_distance,
    }


if __name__ == "__main__":
    zs, zp, zr, n = map(int, sys.argv[1:5])
    m = float(sys.argv[5])
    for key, value in check_planetary(zs, zp, zr, n, m).items():
        print(f"{key}: {value}")
