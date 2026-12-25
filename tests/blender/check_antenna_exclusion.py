"""Run in background Blender. The mast may be tilted or tessellated sparsely."""
from pathlib import Path
import runpy
import numpy as np
find=runpy.run_path(str(Path(__file__).resolve().parents[2]/'scripts/blender/200_collision_exterior.py'))['antenna_faces']
body=[(-950,-2100,0),(950,2100,0),(-700,900,1800),(700,-900,1800)]
faces=[(0,1,2),(1,2,3),(4,5,6)]
for scale in [1,0.01]:
 for flip in [False,True]:
  def check(extra):
   xyz=np.array(body+extra,dtype=float)/(1000*scale)
   return find(xyz[:,[1,0,2]] if flip else xyz,faces,scale)
  assert list(check([(0,1450,1790),(5,1580,1950),(-5,1570,1950)]))==[False,False,True]
  assert check([(-650,500,1950),(650,500,1950),(650,900,1950)]) is None
  assert check([(0,1500,1850),(5,1500,1850),(5,1510,1850)]) is None
  assert check([(0,1500,1950),(-20,500,1800),(20,500,1800)]) is None
print('ANTENNA_CHECKS_PASSED')
