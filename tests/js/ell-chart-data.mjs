import assert from 'node:assert/strict';
import {appendEllPoint} from '../../reactor/server/static/ell-chart-data.js';

const points = [];
assert.equal(appendEllPoint(points,{t:100,index:1,thickness:125,unit:'A',fit_diff:0.01}),true);
assert.equal(points[0].thickness_nm,12.5,'angstrom thickness uses nm on the shared axis');
assert.equal(appendEllPoint(points,{t:100,index:1,thickness:125,unit:'A'}),false,
  'repeated telemetry does not create a new point');
appendEllPoint(points,{t:101,index:2,thickness:13,unit:'nm'});
assert.equal(points[1].new_acquisition,false);
appendEllPoint(points,{t:110,index:1,thickness:14,unit:'nm'});
assert.equal(points[2].new_acquisition,true,'a restarted stream breaks the trace');
appendEllPoint(points,{t:111,index:5,time_s:10,thickness:15,unit:'nm'});
appendEllPoint(points,{t:112,index:6,time_s:0,thickness:16,unit:'nm'});
assert.equal(points[4].new_acquisition,true,'a reset acquisition clock also breaks the trace');
assert.equal(points.length,5,'idle telemetry adds no synthetic samples');
console.log('PASS ellipsometer sparse chart data');
