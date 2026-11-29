"""Checks for sky.py. Each one states what it is asking before it asks it."""
import sys
from datetime import datetime, timedelta
sys.path.insert(0, '/home/claude')
import sky

BALCONY = {
    'name': 'Balcony',
    'lat': 8.3600, 'lon': -13.2328, 'elevation_m': 21,
    # The house is behind him. Everything from 264 round through north to
    # 100 is masonry, and no obstruction altitude describes a wall.
    'view_from_az': 100, 'view_to_az': 264,
    'mask': [
        {'az': 100, 'alt': 30, 'landmark': 'forest hill'},
        {'az': 164, 'alt': 20, 'landmark': 'buildings'},
        {'az': 264, 'alt': 0,  'landmark': 'Atlantic'},
    ],
}
SCOPE = {'name': 'Orion StarBlast 62', 'aperture_mm': 62, 'focal_length_mm': 520}
EPS = [
    {'name': '20mm Plossl', 'focal_mm': 20, 'afov_deg': 50},
    {'name': '4mm Plossl', 'focal_mm': 4, 'afov_deg': 50},
]

fails = []


def check(label, got, want):
    ok = got == want
    print("%-62s %s   got=%r" % (label, "ok" if ok else "FAIL", got))
    if not ok:
        fails.append("%s: got %r want %r" % (label, got, want))


def near(label, got, want, tol):
    ok = got is not None and abs(got - want) <= tol
    print("%-62s %s   got=%r want~%r" % (label, "ok" if ok else "FAIL", got, want))
    if not ok:
        fails.append("%s: got %r want ~%r" % (label, got, want))


print("=" * 86)
print("1. THE HORIZON MASK - does it return what was measured on site")
print("=" * 86)
near("at the measured eastern bearing 100 -> 30 deg blocked",
     sky.mask_blocked_alt(BALCONY['mask'], 100)[0], 30.0, 0.01)
near("at the measured southern bearing 164 -> 20 deg blocked",
     sky.mask_blocked_alt(BALCONY['mask'], 164)[0], 20.0, 0.01)
near("at the measured western bearing 264 -> 0 deg blocked",
     sky.mask_blocked_alt(BALCONY['mask'], 264)[0], 0.0, 0.01)
near("halfway between 100 and 164 -> halfway between 30 and 20",
     sky.mask_blocked_alt(BALCONY['mask'], 132)[0], 25.0, 0.3)
check("a measured bearing is reported as measured",
      sky.mask_blocked_alt(BALCONY['mask'], 132)[1], True)
check("the forest hill bearing is inside the view arc",
      sky.in_view_arc(BALCONY, 100), True)
check("due south is inside the view arc", sky.in_view_arc(BALCONY, 180), True)
check("due north is NOT - that is his own house",
      sky.in_view_arc(BALCONY, 0), False)
check("NNE is NOT - still the house", sky.in_view_arc(BALCONY, 20), False)
check("WNW is NOT - past the western edge of the view",
      sky.in_view_arc(BALCONY, 300), False)
check("a site with no view arc set sees the whole sky",
      sky.in_view_arc({'mask': []}, 0), True)

print()
print("=" * 86)
print("2. FISTS AND COMPASS - the units he actually measures in")
print("=" * 86)
check("straight up is 9 fists (the check that caught the waist-level survey)",
      sky.fists(90), 9.0)
check("30 degrees is 3 fists", sky.fists(30), 3.0)
check("bearing 264 reads as W (258.75-281.25 is the W sector)", sky.compass(264), 'W')
check("bearing 100 reads as E", sky.compass(100), 'E')
check("landmark named for a bearing near the hill",
      sky.landmark_for(BALCONY, 105), 'forest hill')
check("no landmark claimed at bearing 50, 50 deg from the nearest point",
      sky.landmark_for(BALCONY, 50), None)
check("nothing north is offered at all now",
      [r for r in sky.targets_tonight(BALCONY, datetime(2026, 11, 29, 12, 0))['targets']
       if r['compass'] in ('N', 'NNE', 'NNW', 'NE', 'NW')], [])

print()
print("=" * 86)
print("3. MAXIMUM ALTITUDE - against the three numbers the design predicts")
print("=" * 86)
# max alt = 90 - |lat - dec|, computed independently of ephem
for name, dec_deg, want in (("Omega Centauri", -47.479, 34.2),
                            ("Eta Carinae", -59.868, 21.8),
                            ("Acrux", -63.099, 18.5)):
    near("%s transits at" % name, round(90 - abs(8.36 - dec_deg), 1), want, 0.2)

print()
print("=" * 86)
print("4. DARK WINDOW for tonight at the balcony")
print("=" * 86)
now = datetime(2026, 11, 29, 12, 0, 0)
d = sky.dark_window(BALCONY, now)
for k in ('nautical', 'astronomical'):
    print("  %-14s dusk %s   dawn %s" % (k, d[k]['dusk'], d[k]['dawn']))
print("  moon           %.1f%% lit   %s" % (d['moon']['illumination_pct'],
                                            d['moon']['note']))
ok = d['nautical']['dusk'] and d['astronomical']['dusk'] > d['nautical']['dusk']
check("astronomical dusk comes after nautical dusk", bool(ok), True)

# Regression: moon.phase must be read BEFORE next_rising/next_setting, which
# recompute the body at the time they find. Reading it afterwards reported the
# phase at the next moonset - 58.2% instead of 69.3% at 12:00 on 2026-11-29,
# across the 60% line that drops faint targets.
import ephem as _e
bad = []
for _h, _m in ((10, 21), (12, 0), (18, 0), (23, 30)):
    _t = datetime(2026, 11, 29, _h, _m)
    _rep = sky.dark_window(BALCONY, _t)['moon']['illumination_pct']
    _o = _e.Observer()
    _o.lat, _o.lon, _o.elevation = '8.36', '-13.2328', 21.0
    _o.date = _t
    _mo = _e.Moon()
    _mo.compute(_o)
    if abs(_rep - round(float(_mo.phase), 1)) >= 0.05:
        bad.append((str(_t), _rep, round(float(_mo.phase), 1)))
check("moon illumination is the phase at the asked-for time, not at moonset",
      bad, [])
check("and rise/set survive being read after it",
      sky.dark_window(BALCONY, datetime(2026, 11, 29, 12, 0))['moon']['rise']
      is not None, True)

print()
print("=" * 86)
print("5. TARGETS - and the two the mask must exclude")
print("=" * 86)
t = sky.targets_tonight(BALCONY, now)
names = [r['name'] for r in t['targets']]
print("  %d target(s) clear the balcony tonight:" % len(t['targets']))
for r in t['targets']:
    flag = '' if r['bearing_measured'] else '   [bearing not surveyed]'
    print("    %-24s %5.1f deg (%.1f fists)  %-4s %s-%s  %dmin%s"
          % (r['name'], r['peak_alt_deg'], r['peak_alt_fists'], r['compass'],
             r['from'].strftime('%H:%M'), r['to'].strftime('%H:%M'),
             r['minutes'], flag))
check("Acrux must NOT be listed - it tops out below the rooflines",
      'Acrux' in names, False)
check("the Moon must NOT be listed - it peaks NNE, behind the house",
      'Moon' in names, False)
check("Jupiter must NOT be listed - same reason",
      'Jupiter' in names, False)
check("Saturn MUST be listed - it transits due south, in full view",
      'Saturn' in names, True)
check("Carina Nebula region must NOT be listed - dec -64 from lat +8",
      'Carina Nebula region' in names, False)
check("every listed target peaks above its own blocked altitude",
      all(r['peak_alt_deg'] > sky.mask_blocked_alt(BALCONY['mask'], r['peak_az_deg'])[0]
          for r in t['targets']), True)
check("no target reports a window shorter than the 20 minute floor",
      all(r['minutes'] >= 20 for r in t['targets']), True)
if t['targets']:
    print("\n  pointing line for the highest:")
    print("    " + sky.pointing_line(t['targets'][0]))

print()
print("=" * 86)
print("6. EYEPIECES - the 4mm should be argued against on all three counts")
print("=" * 86)
k = sky.eyepiece_advice(SCOPE, EPS, humidity_pct=88, cloud_pct=20)
for r in k['eyepieces']:
    print("  %-14s %4dx  exit pupil %.2fmm  field %s  ceiling=%s pupil=%s"
          % (r['name'], r['power'], r['exit_pupil_mm'], r['true_field_deg'],
             'OVER' if r['over_ceiling'] else 'ok',
             'TOO SMALL' if r['exit_pupil_too_small'] else 'ok'))
check("ceiling is 2x aperture = 124x", k['ceiling_power'], 124)
check("20mm gives 26x", k['eyepieces'][0]['power'], 26)
check("4mm gives 130x", k['eyepieces'][1]['power'], 130)
check("130x is flagged as over the ceiling", k['eyepieces'][1]['over_ceiling'], True)
check("0.48mm exit pupil is flagged as too small",
      k['eyepieces'][1]['exit_pupil_too_small'], True)
check("at 88% humidity the air is not called steady", k['air_is_steady'], False)
check("it starts him on the 20mm", k['start_with']['name'], '20mm Plossl')
check("the 9mm gap advice is offered", bool(k['gap_advice']), True)
print("  warnings:")
for w in k['warnings']:
    for why in w['why']:
        print("    %-14s %s" % (w['name'], why))
print("  gap: %s" % k['gap_advice'])

print()
print("=" * 86)
print("7. WEATHER - with an injected forecast, so no network is involved")
print("=" * 86)


def fake_clear(lat, lon):
    base = datetime(2026, 11, 29, 0, 0)
    times, cloud, hum, vis, rain = [], [], [], [], []
    for i in range(48):
        times.append((base + timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M'))
        cloud.append(10 if 19 <= i <= 23 else 70)
        hum.append(80)
        vis.append(24000)
        rain.append(5)
    return {'hourly': {'time': times, 'cloud_cover': cloud,
                       'relative_humidity_2m': hum, 'visibility': vis,
                       'precipitation_probability': rain}}


def fake_overcast(lat, lon):
    d = fake_clear(lat, lon)
    d['hourly']['cloud_cover'] = [95] * 48
    return d


def fake_broken(lat, lon):
    raise urllib_error()


class urllib_error(Exception):
    pass


naut = d['nautical']
w = sky.weather_for_window(BALCONY, naut['dusk'], naut['dawn'], fetch=fake_clear)
check("a clear gap in the dark hours is found", w['worth_it'], True)
check("only the dark hours are considered, not all 48",
      len(w['hours']) <= 16, True)
w2 = sky.weather_for_window(BALCONY, naut['dusk'], naut['dawn'], fetch=fake_overcast)
check("95% cloud all night is not worth it", w2['worth_it'], False)
w3 = sky.weather_for_window(BALCONY, naut['dusk'], naut['dawn'], fetch=fake_broken)
check("an unreachable forecast reports ok=False, never a clear night",
      w3['ok'], False)

print()
print("=" * 86)
print("8. THE VERDICT - the three it has to get right")
print("=" * 86)
v = sky.tonight(BALCONY, SCOPE, EPS, when=now, fetch=fake_clear)
check("clear gap + targets -> go", v['verdict'], 'go')
print("    why: %s" % "; ".join(v['why']))
v2 = sky.tonight(BALCONY, SCOPE, EPS, when=now, fetch=fake_overcast)
check("overcast all night -> skip", v2['verdict'], 'skip')
print("    why: %s" % "; ".join(v2['why']))
v3 = sky.tonight(BALCONY, SCOPE, EPS, when=now, fetch=fake_broken)
check("no forecast -> unknown, NOT go", v3['verdict'], 'unknown')
print("    why: %s" % "; ".join(v3['why']))

print()
print("=" * 86)
print("9. SEASON - encoded, not discovered")
print("=" * 86)
check("July is called rainy season",
      'Rainy season' in (sky.season_note(datetime(2026, 7, 1)) or ''), True)
check("January warns about Harmattan dust",
      'Harmattan' in (sky.season_note(datetime(2027, 1, 1)) or ''), True)
check("November has no seasonal caveat", sky.season_note(datetime(2026, 11, 29)), None)

print()
print("=" * 86)
if fails:
    print("%d FAILURE(S)" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("ALL CHECKS PASSED")
