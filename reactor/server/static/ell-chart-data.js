// Reactor telemetry repeats the last FS-1 point at 5 Hz. Keep only actual
// measurements and separate acquisitions so a stopped trace has no extension.
export function appendEllPoint(points, raw, gapS=5){
  if(!raw || !Number.isFinite(raw.t) || !Number.isFinite(raw.index)) return false;
  const last = points[points.length-1];
  if(last && raw.t <= last.t) return false;
  const thickness = Number.isFinite(raw.thickness) ? raw.thickness : null;
  const thicknessNm = Number.isFinite(raw.thickness_nm) ? raw.thickness_nm
    : thickness == null ? null : raw.unit === "A" ? thickness/10
    : raw.unit === "nm" ? thickness : null;
  points.push({t:raw.t,index:raw.index,time_s:raw.time_s,fit_diff:raw.fit_diff,
    thickness_nm:thicknessNm,
    new_acquisition:!!raw.new_acquisition || !last || raw.index <= 1
      || (Number.isFinite(raw.time_s) && Number.isFinite(last.time_s)
          && raw.time_s < last.time_s)
      || raw.index < last.index || raw.t-last.t > gapS});
  if(points.length > 3600) points.shift();
  return true;
}
