"""blender -b --factory-startup --python-exit-code 1 -P tests/blender/check_fit_fields.py"""
from pathlib import Path
import runpy
import numpy as np

tools = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/blender/_fit_views.py"))
fields = tools["fit_fields"]
grid = np.arange(81).reshape(9, 9)
xy = np.column_stack(np.unravel_index(grid.ravel(), grid.shape)) * 50.
flat = np.column_stack((xy, np.zeros(len(xy))))
edges = np.vstack([np.column_stack((grid[:, :-1].ravel(), grid[:, 1:].ravel())),
                   np.column_stack((grid[:-1].ravel(), grid[1:].ravel()))])
normal = np.tile([0., 0., 1.], (len(flat), 1))
seam = np.zeros(len(flat), bool)
for scale in (.97, 1., 1.02):
    fold, stretch, relief = fields(flat * scale + 340, edges, normal, flat, seam)
    assert np.allclose(stretch, max(0, scale - 1))
    assert np.allclose(fold, 0) and np.allclose(relief, 0)
seam[grid[:, 3]] = True
altered = flat.copy()
altered[seam] += 20.
assert np.allclose(fields(flat, edges, normal, altered, seam)[1], 0)
normal[grid[:, 5]] = [.6, 0., .8]
fold, stretch, relief = fields(flat, edges, normal, None, seam)
assert stretch is None and fold[grid[4, 5]] > .20 and fold[grid[4, 0]] == 0
print("FIT_FIELDS_OK")
