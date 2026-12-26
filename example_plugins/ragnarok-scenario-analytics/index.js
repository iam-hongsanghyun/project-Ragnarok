/*
 * ragnarok-scenario-analytics — 100% frontend plugin (SDK v2)
 * ===========================================================
 * Post-run, system-level analytics for the 11th-Basic-Plan alternative-scenario
 * study. Reads the solved run result in the browser (no backend) and emits, for
 * the CURRENT run, the charts + numbers the research figures need:
 *
 *   A. Generation & capacity mix  — generation donut, installed-capacity bar,
 *                                    capacity-by-year stacked bar, RE share.
 *   B. Hourly dispatch + SMP       — stacked-area dispatch over a window, system
 *                                    load line, SMP line, zero-price-hours %.
 *   C. Emissions vs targets        — cumulative CO2 area, CO2-vs-NDC bar,
 *                                    emission factor, emissions-by-carrier table.
 *   D. Regional flows + adequacy   — inter-region flow map (carrier-mix pies),
 *                                    peak demand & reserve margin, load-duration.
 *
 * Single solved run at a time (no scenario library). Installed capacity comes
 * from the run's embedded network (`result.outputs.static.generators`), so no
 * own server is needed. Region helpers + flow map reuse the region-analyzer.
 */
'use strict';

function num(v) { var n = typeof v === 'number' ? v : parseFloat(v); return isFinite(n) ? n : 0; }
function round(v, dp) { var f = Math.pow(10, dp == null ? 3 : dp); return Math.round(num(v) * f) / f; }

// Carriers treated as renewable for the "renewable share" KPI.
var RE_CARRIERS = { solar: true, wind: true, hydro: true, bio: true };

// Embedded bus -> province (official name) for the standard KR model, so a
// numbered nodal bus maps to a region (run result carries no bus province).
var BUS_PROVINCE = {"1": "Gangwon-do", "2": "Gyeonggi-do", "3": "Gyeonggi-do", "4": "Gyeonggi-do", "5": "Gyeonggi-do", "6": "Incheon", "7": "Gyeonggi-do", "8": "Gyeonggi-do", "9": "Seoul", "10": "Gyeonggi-do", "11": "Gyeonggi-do", "12": "Seoul", "13": "Seoul", "14": "Seoul", "15": "Gyeonggi-do", "16": "Gyeonggi-do", "17": "Seoul", "18": "Seoul", "19": "Seoul", "20": "Gyeonggi-do", "21": "Incheon", "22": "Seoul", "23": "Seoul", "24": "Seoul", "25": "Incheon", "26": "Gyeonggi-do", "27": "Incheon", "28": "Gyeonggi-do", "29": "Seoul", "30": "Seoul", "31": "Seoul", "32": "Gyeonggi-do", "33": "Seoul", "34": "Incheon", "35": "Gyeonggi-do", "36": "Gyeonggi-do", "37": "Incheon", "38": "Gyeonggi-do", "39": "Gyeonggi-do", "40": "Gyeonggi-do", "41": "Gyeonggi-do", "42": "Gyeonggi-do", "43": "Gyeonggi-do", "44": "Gyeonggi-do", "45": "Gyeonggi-do", "46": "Gyeonggi-do", "47": "Gyeonggi-do", "48": "Gyeonggi-do", "49": "Gyeonggi-do", "50": "Gyeonggi-do", "51": "Gyeonggi-do", "52": "Chungcheongbuk-do", "53": "Chungcheongnam-do", "54": "Chungcheongbuk-do", "55": "Chungcheongnam-do", "56": "Chungcheongbuk-do", "57": "Chungcheongnam-do", "58": "Chungcheongnam-do", "59": "Chungcheongnam-do", "60": "Chungcheongnam-do", "61": "Chungcheongbuk-do", "62": "Chungcheongbuk-do", "63": "Chungcheongnam-do", "64": "Sejong", "65": "Gangwon-do", "66": "Gangwon-do", "67": "Gangwon-do", "68": "Gangwon-do", "69": "Gangwon-do", "70": "Gangwon-do", "71": "Gangwon-do", "72": "Gangwon-do", "73": "Gangwon-do", "74": "Gangwon-do", "75": "Gangwon-do", "76": "Gangwon-do", "77": "Gangwon-do", "78": "Gangwon-do", "79": "Gangwon-do", "80": "Gangwon-do", "81": "Chungcheongbuk-do", "82": "Gyeongsangbuk-do", "83": "Chungcheongbuk-do", "84": "Chungcheongbuk-do", "85": "Gyeongsangbuk-do", "86": "Gyeongsangbuk-do", "87": "Gyeongsangbuk-do", "88": "Gyeongsangbuk-do", "89": "Gyeongsangbuk-do", "90": "Gyeongsangbuk-do", "91": "Chungcheongbuk-do", "92": "Chungcheongbuk-do", "93": "Gyeongsangbuk-do", "94": "Gyeongsangbuk-do", "95": "Gyeongsangbuk-do", "96": "Chungcheongnam-do", "97": "Chungcheongnam-do", "98": "Daejeon", "99": "Daejeon", "100": "Chungcheongnam-do", "101": "Daejeon", "102": "Chungcheongbuk-do", "103": "Chungcheongnam-do", "104": "Chungcheongnam-do", "105": "Chungcheongnam-do", "106": "Chungcheongnam-do", "107": "Jeonbuk-do", "108": "Jeonbuk-do", "109": "Jeonbuk-do", "110": "Jeonbuk-do", "111": "Jeonbuk-do", "112": "Jeonbuk-do", "113": "Jeonbuk-do", "114": "Jeonbuk-do", "115": "Jeonbuk-do", "116": "Jeonbuk-do", "117": "Jeonbuk-do", "118": "Jeonbuk-do", "119": "Jeonbuk-do", "120": "Jeonbuk-do", "121": "Jeollanam-do", "122": "Jeollanam-do", "123": "Jeollanam-do", "124": "Jeollanam-do", "125": "Jeollanam-do", "126": "Gwangju", "127": "Gwangju", "128": "Gwangju", "129": "Jeollanam-do", "130": "Jeollanam-do", "131": "Jeollanam-do", "132": "Jeollanam-do", "133": "Jeollanam-do", "134": "Jeollanam-do", "135": "Jeollanam-do", "136": "Jeollanam-do", "137": "Jeollanam-do", "138": "Jeollanam-do", "139": "Jeollanam-do", "140": "Jeollanam-do", "141": "Jeollanam-do", "142": "Jeollanam-do", "143": "Jeollanam-do", "144": "Jeollanam-do", "145": "Jeollanam-do", "146": "Daegu", "147": "Chungcheongbuk-do", "148": "Gyeongsangbuk-do", "149": "Gyeongsangbuk-do", "150": "Gyeongsangbuk-do", "151": "Gyeongsangbuk-do", "152": "Gyeongsangbuk-do", "153": "Gyeongsangbuk-do", "154": "Gyeongsangbuk-do", "155": "Daegu", "156": "Daegu", "157": "Daegu", "158": "Gyeongsangbuk-do", "159": "Gyeongsangbuk-do", "160": "Daegu", "161": "Gyeongsangbuk-do", "162": "Gyeongsangnam-do", "163": "Gyeongsangbuk-do", "164": "Gyeongsangnam-do", "165": "Ulsan", "166": "Ulsan", "167": "Ulsan", "168": "Gyeongsangnam-do", "169": "Gyeongsangnam-do", "170": "Gyeongsangnam-do", "171": "Gyeongsangnam-do", "172": "Gyeongsangnam-do", "173": "Gyeongsangnam-do", "174": "Gyeongsangnam-do", "175": "Busan", "176": "Gyeongsangnam-do", "177": "Gyeongsangnam-do", "178": "Gyeongsangnam-do", "179": "Busan", "180": "Gyeongsangnam-do", "181": "Busan", "182": "Busan", "183": "Gyeongsangnam-do", "184": "Busan", "185": "Busan", "186": "Busan", "187": "Busan", "188": "Gyeongsangnam-do", "189": "Gyeongsangnam-do", "190": "Gyeongsangnam-do", "191": "Gyeongsangnam-do", "192": "Gyeongsangnam-do", "193": "Gyeongsangnam-do", "194": "Jeju-do", "195": "Gyeongsangbuk-do", "196": "Gyeongsangbuk-do", "197": "Jeollanam-do", "198": "Jeonbuk-do", "199": "Gyeonggi-do", "200": "Gyeonggi-do", "201": "Gyeonggi-do", "202": "Chungcheongnam-do", "203": "Incheon", "204": "Incheon"};

var PROVINCE_CENTROID = {
  "Gangwon-do": [37.8, 128.2], "Gyeonggi-do": [37.4, 127.2], "Gyeongsangnam-do": [35.4, 128.2],
  "Gyeongsangbuk-do": [36.4, 128.9], "Gwangju": [35.16, 126.85], "Daegu": [35.87, 128.60],
  "Daejeon": [36.35, 127.38], "Busan": [35.18, 129.07], "Seoul": [37.57, 126.98],
  "Sejong": [36.48, 127.29], "Ulsan": [35.54, 129.31], "Incheon": [37.46, 126.71],
  "Jeollanam-do": [34.9, 126.9], "Jeonbuk-do": [35.7, 127.1], "Jeju-do": [33.38, 126.55],
  "Chungcheongnam-do": [36.5, 126.8], "Chungcheongbuk-do": [36.8, 127.7]
};

// Region names in Korean script, as a model may hold them -> the names used here.
var NATIVE_NAMES = {
  "\uac15\uc6d0": "Gangwon", "\uacbd\uae30": "Gyeonggi", "\uacbd\ub0a8": "Gyeongnam", "\uacbd\ubd81": "Gyeongbuk",
  "\uad11\uc8fc": "Gwangju", "\ub300\uad6c": "Daegu", "\ub300\uc804": "Daejeon", "\ubd80\uc0b0": "Busan",
  "\uc11c\uc6b8": "Seoul", "\uc138\uc885": "Sejong", "\uc6b8\uc0b0": "Ulsan", "\uc778\ucc9c": "Incheon",
  "\uc804\ub0a8": "Jeonnam", "\uc804\ubd81": "Jeonbuk", "\uc81c\uc8fc": "Jeju", "\ucda9\ub0a8": "Chungnam",
  "\ucda9\ubd81": "Chungbuk", "\uac15\uc6d0\ud2b9\ubcc4\uc790\uce58\ub3c4": "Gangwon-do",
  "\uacbd\uae30\ub3c4": "Gyeonggi-do", "\uacbd\uc0c1\ub0a8\ub3c4": "Gyeongsangnam-do",
  "\uacbd\uc0c1\ubd81\ub3c4": "Gyeongsangbuk-do", "\uad11\uc8fc\uad11\uc5ed\uc2dc": "Gwangju",
  "\ub300\uad6c\uad11\uc5ed\uc2dc": "Daegu", "\ub300\uc804\uad11\uc5ed\uc2dc": "Daejeon",
  "\ubd80\uc0b0\uad11\uc5ed\uc2dc": "Busan", "\uc11c\uc6b8\ud2b9\ubcc4\uc2dc": "Seoul",
  "\uc138\uc885\ud2b9\ubcc4\uc790\uce58\uc2dc": "Sejong", "\uc6b8\uc0b0\uad11\uc5ed\uc2dc": "Ulsan",
  "\uc778\ucc9c\uad11\uc5ed\uc2dc": "Incheon", "\uc804\ub77c\ub0a8\ub3c4": "Jeollanam-do",
  "\uc804\ubd81\ud2b9\ubcc4\uc790\uce58\ub3c4": "Jeonbuk-do", "\uc81c\uc8fc\ud2b9\ubcc4\uc790\uce58\ub3c4": "Jeju-do",
  "\ucda9\uccad\ub0a8\ub3c4": "Chungcheongnam-do", "\ucda9\uccad\ubd81\ub3c4": "Chungcheongbuk-do",
  "\uc721\uc9c0": "Mainland", "\uc218\ub3c4\uad8c": "Capital area", "\uacbd\uc0c1": "Gyeongsang",
  "\uc804\ub77c": "Jeolla", "\ucda9\uccad": "Chungcheong"
};

function makeRegionResolver(config) {
  var byRegion = config.aggregate_by_region !== false; // default on
  var pm = Array.isArray(config.province_mapping) ? config.province_mapping : [];
  var rc = (config.region_column ? String(config.region_column) : '').trim();
  var col = rc === 'province' ? 'short' : rc;
  var pmLookup = {};
  if (byRegion && col) {
    pm.forEach(function (row) {
      row = row || {};
      var val = row[col];
      if (val == null || String(val).trim() === '') return;
      var v = String(val).trim();
      if (row.short) pmLookup[String(row.short).trim()] = v;
      if (row.official) pmLookup[String(row.official).trim()] = v;
    });
    // The model or the table may hold a name in Korean script: either spelling finds the row.
    Object.keys(NATIVE_NAMES).forEach(function (native) {
      var name = NATIVE_NAMES[native];
      if (pmLookup[name] != null) { if (pmLookup[native] == null) pmLookup[native] = pmLookup[name]; }
      else if (pmLookup[native] != null) pmLookup[name] = pmLookup[native];
    });
  }
  return function (bus) {
    var b = String(bus == null ? '' : bus);
    if (!byRegion) return b;
    if (col && Object.prototype.hasOwnProperty.call(pmLookup, b)) return pmLookup[b];
    var prov = BUS_PROVINCE[b];
    if (prov != null) {
      if (col && Object.prototype.hasOwnProperty.call(pmLookup, prov)) return pmLookup[prov];
      return prov;
    }
    return b;
  };
}

function csvFromRows(rows) {
  if (!Array.isArray(rows) || rows.length === 0) return '(none)';
  var header = Object.keys(rows[0]);
  var lines = [header.join(',')];
  for (var i = 0; i < rows.length; i++) {
    var r = rows[i];
    lines.push(header.map(function (h) { var v = r[h]; return v == null ? '' : String(v); }).join(','));
  }
  return lines.join('\n');
}

function snapshotLabels(details) {
  var g = details.generators || {};
  var keys = Object.keys(g);
  for (var i = 0; i < keys.length; i++) {
    if (Array.isArray(g[keys[i]].outputSeries) && g[keys[i]].outputSeries.length) {
      return g[keys[i]].outputSeries.map(function (p) { return p.label != null ? String(p.label) : String(p.timestamp || ''); });
    }
  }
  return [];
}

// Installed capacity (MW) by carrier from the run's embedded network, and an
// optional capacity-by-build-year stacked-bar dataset (build_year ≤ y < close_year;
// missing build_year = "always built", missing close_year = "never closes").
function capacityFromOutputs(result, gens) {
  var statics = (result.outputs && result.outputs.static && result.outputs.static.generators) || {};
  var names = Object.keys(statics);
  var capByCarrier = {};            // carrier -> MW
  var fleet = [];                   // {cap, carrier, by, cy}
  names.forEach(function (name) {
    var s = statics[name] || {};
    var capRaw = (s.p_nom_opt != null && s.p_nom_opt !== '') ? s.p_nom_opt : s.p_nom;
    var cap = num(capRaw);
    var carrier = String((s.carrier != null ? s.carrier : (gens[name] && gens[name].carrier)) || 'other').trim() || 'other';
    capByCarrier[carrier] = (capByCarrier[carrier] || 0) + cap;
    var by = (s.build_year != null && s.build_year !== '') ? Math.round(num(s.build_year)) : null;
    var cy = (s.close_year != null && s.close_year !== '') ? Math.round(num(s.close_year)) : null;
    fleet.push({ cap: cap, carrier: carrier, by: by, cy: cy });
  });
  var totalCapMW = 0;
  Object.keys(capByCarrier).forEach(function (c) { totalCapMW += capByCarrier[c]; });
  return { capByCarrier: capByCarrier, totalCapMW: totalCapMW, fleet: fleet, hasAny: names.length > 0 };
}

function capacityByYearRows(fleet, carriers) {
  var finiteBuild = fleet.filter(function (r) { return r.by != null; }).map(function (r) { return r.by; });
  if (!finiteBuild.length) return null;                 // no build_year info → skip
  var finiteClose = fleet.filter(function (r) { return r.cy != null; }).map(function (r) { return r.cy; });
  var start = Math.min.apply(null, finiteBuild);
  var end = Math.max.apply(null, finiteBuild.concat(finiteClose.length ? finiteClose : finiteBuild));
  if (end < start) end = start;
  if (end - start > 60) end = start + 60;               // guard absurd close years
  var rows = [];
  for (var y = start; y <= end; y++) {
    var row = { label: String(y) };
    carriers.forEach(function (c) { row[c] = 0; });
    fleet.forEach(function (r) {
      var built = (r.by == null) || (r.by <= y);
      var open = (r.cy == null) || (y < r.cy);
      if (built && open && Object.prototype.hasOwnProperty.call(row, r.carrier)) {
        row[r.carrier] = round(row[r.carrier] + r.cap / 1000, 3);   // GW
      }
    });
    rows.push(row);
  }
  return rows;
}

module.exports = {
  analyze: function analyze(result, config) {
    config = config || {};
    if (!result || typeof result !== 'object' || !result.assetDetails) {
      return { note: 'No run result yet — run the model in Ragnarok first.' };
    }
    var details = result.assetDetails;
    var gens = details.generators || {};
    var buses = details.buses || {};
    var branches = details.branches || {};

    var weight = (result.runMeta && result.runMeta.snapshotWeight != null) ? num(result.runMeta.snapshotWeight) : 1;
    if (!(weight > 0)) weight = 1;

    var unit = String(config.energy_unit || 'TWh').toUpperCase();
    var scale = unit === 'MWH' ? 1 : unit === 'TWH' ? 1e-6 : 1e-3;
    var unitLabel = unit === 'MWH' ? 'MWh' : unit === 'TWH' ? 'TWh' : 'GWh';
    var E = function (mwh) { return round(mwh * scale, 4); };

    var labels = snapshotLabels(details);
    var nSnap = labels.length;
    var start = Math.max(0, Math.floor(num(config.dispatch_start)));
    var hours = (config.dispatch_hours != null && num(config.dispatch_hours) > 0) ? Math.floor(num(config.dispatch_hours)) : 168;
    var winEnd = Math.min(nSnap, start + hours);

    // ── Generation by carrier: energy total + hourly (for dispatch & mix) ────
    var carrierEnergy = {};                 // carrier -> MWh
    var carrierHourly = {};                 // carrier -> [MW per snapshot]
    var curtailRE = 0, outputRE = 0;        // for renewable curtailment %
    var totalGenMWh = 0;
    Object.keys(gens).forEach(function (name) {
      var g = gens[name] || {};
      var carrier = String(g.carrier == null ? 'other' : g.carrier).trim() || 'other';
      var out = g.outputSeries || [];
      if (!carrierHourly[carrier]) carrierHourly[carrier] = new Array(nSnap).fill(0);
      var mwh = 0;
      for (var i = 0; i < out.length; i++) {
        var mw = Math.max(num(out[i].output), 0);
        mwh += mw * weight;
        if (i < nSnap) carrierHourly[carrier][i] += mw;
      }
      carrierEnergy[carrier] = (carrierEnergy[carrier] || 0) + mwh;
      totalGenMWh += mwh;
      if (RE_CARRIERS[carrier]) {
        var cur = g.curtailmentSeries || [];
        for (var k = 0; k < cur.length; k++) curtailRE += Math.max(num(cur[k].curtailment), 0) * weight;
        outputRE += mwh;
      }
    });
    var carriers = Object.keys(carrierEnergy).sort();

    // ── System load per snapshot (sum of bus loads) ──────────────────────────
    var loadHourly = new Array(nSnap).fill(0);
    Object.keys(buses).forEach(function (name) {
      var ns = (buses[name] || {}).netSeries || [];
      for (var t = 0; t < ns.length && t < nSnap; t++) loadHourly[t] += num(ns[t].load);
    });
    var peakDemand = 0;
    for (var p = 0; p < nSnap; p++) if (loadHourly[p] > peakDemand) peakDemand = loadHourly[p];

    // ── SMP + emissions system series ────────────────────────────────────────
    var smp = (result.systemPriceSeries || []).map(function (x) { return num(x.value); });
    var smpAvg = smp.length ? round(smp.reduce(function (a, b) { return a + b; }, 0) / smp.length, 1) : 0;
    var zeroHours = smp.filter(function (v) { return v <= 0.5; }).length;
    var zeroPricePct = smp.length ? round(zeroHours / smp.length * 100, 1) : 0;

    var emisSeries = (result.systemEmissionsSeries || []).map(function (x) { return num(x.value) * weight; }); // tCO2/snapshot
    var totalCO2t = emisSeries.reduce(function (a, b) { return a + b; }, 0);
    var totalCO2Mt = round(totalCO2t / 1e6, 3);
    var emissionFactor = totalGenMWh > 0 ? round(totalCO2t / totalGenMWh * 1000, 1) : 0; // gCO2/kWh

    // ── Installed capacity (from embedded network) ───────────────────────────
    var cap = capacityFromOutputs(result, gens);
    var capCarriers = Object.keys(cap.capByCarrier).sort();
    var reserveMargin = peakDemand > 0 ? round((cap.totalCapMW - peakDemand) / peakDemand * 100, 1) : 0;

    // Renewable share %
    var reMWh = 0;
    Object.keys(carrierEnergy).forEach(function (c) { if (RE_CARRIERS[c]) reMWh += carrierEnergy[c]; });
    var rePct = totalGenMWh > 0 ? round(reMWh / totalGenMWh * 100, 1) : 0;
    var curtailPct = (outputRE + curtailRE) > 0 ? round(curtailRE / (outputRE + curtailRE) * 100, 2) : 0;

    // ── Inter-region flows (reuse region resolver + centroids) ───────────────
    var regionOf = makeRegionResolver(config);
    var genTotalByRegion = {};   // region -> carrier -> MWh
    var regionSet = {};
    Object.keys(gens).forEach(function (name) {
      var g = gens[name] || {};
      var region = regionOf(g.bus);
      var carrier = String(g.carrier == null ? 'other' : g.carrier).trim() || 'other';
      regionSet[region] = true;
      var out = g.outputSeries || [];
      var mwh = 0; for (var i = 0; i < out.length; i++) mwh += Math.max(num(out[i].output), 0) * weight;
      if (!genTotalByRegion[region]) genTotalByRegion[region] = {};
      genTotalByRegion[region][carrier] = (genTotalByRegion[region][carrier] || 0) + mwh;
    });
    var pairNet = {}, pairOrder = {};
    Object.keys(branches).forEach(function (name) {
      var br = branches[name] || {};
      var rA = regionOf(br.bus0), rB = regionOf(br.bus1);
      if (rA === rB) return;
      var a = rA, b = rB, sign = 1;
      if (rA > rB) { a = rB; b = rA; sign = -1; }
      var key = a + '||' + b;
      pairOrder[key] = [a, b];
      var fs = br.flowSeries || [], netMwh = 0;
      for (var i = 0; i < fs.length; i++) netMwh += num(fs[i].p0) * sign * weight;
      pairNet[key] = (pairNet[key] || 0) + netMwh;
    });
    var flowRows = Object.keys(pairNet).map(function (key) {
      var ab = pairOrder[key], net = pairNet[key];
      var from = net >= 0 ? ab[0] : ab[1], to = net >= 0 ? ab[1] : ab[0];
      return { from: from, to: to, ['net_' + unitLabel]: E(Math.abs(net)) };
    }).sort(function (x, y) { return y['net_' + unitLabel] - x['net_' + unitLabel]; });

    // Region centroids → map nodes (carrier-mix pie) + edges (net flow)
    var PM2 = Array.isArray(config.province_mapping) ? config.province_mapping : [];
    var rcol = (config.region_column ? String(config.region_column) : '').trim();
    var ccol = rcol === 'province' ? 'short' : rcol;
    var officialsByRegion = {};
    PM2.forEach(function (row) {
      if (!row) return;
      var official = row.official != null ? String(row.official).trim() : '';
      if (!official) return;
      var regionVal = (ccol && row[ccol] != null && String(row[ccol]).trim() !== '') ? String(row[ccol]).trim() : (row.short != null ? String(row.short).trim() : '');
      if (!regionVal) return;
      (officialsByRegion[regionVal] = officialsByRegion[regionVal] || []).push(official);
    });
    var regionCentroid = function (region) {
      var known = PROVINCE_CENTROID[NATIVE_NAMES[region] || region];
      if (known) return known;
      var offs = officialsByRegion[region];
      if (!offs || !offs.length) return null;
      var lat = 0, lon = 0, n = 0;
      offs.forEach(function (o) { var c = PROVINCE_CENTROID[NATIVE_NAMES[o] || o]; if (c) { lat += c[0]; lon += c[1]; n++; } });
      return n ? [lat / n, lon / n] : null;
    };
    var mapNodes = [], nodeHas = {};
    Object.keys(regionSet).sort().forEach(function (r) {
      var c = regionCentroid(r);
      if (!c) return;
      nodeHas[r] = true;
      var tot = 0, mix = [];
      Object.keys(genTotalByRegion[r] || {}).forEach(function (cc) { tot += genTotalByRegion[r][cc]; });
      carriers.forEach(function (cc) { var v = E((genTotalByRegion[r] && genTotalByRegion[r][cc]) || 0); if (v > 0) mix.push({ label: cc, value: v }); });
      mapNodes.push({ id: r, label: r, lat: c[0], lon: c[1], value: E(tot), mix: mix });
    });
    var mapEdges = flowRows.filter(function (f) { return nodeHas[f.from] && nodeHas[f.to]; })
      .map(function (f) { var v = f['net_' + unitLabel]; return { from: f.from, to: f.to, value: v, label: f.from + ' → ' + f.to + ': ' + v + ' ' + unitLabel }; });

    // ── Build chart specs ────────────────────────────────────────────────────
    var genMixDonut = {
      kind: 'donut', description: 'Generation by carrier (' + unitLabel + ')',
      slices: carriers.map(function (c) { return { label: c, value: E(carrierEnergy[c]) }; }).filter(function (s) { return s.value > 0; }),
    };
    var capBar = {
      kind: 'bar', description: 'Installed capacity by carrier (GW)', yAxisTitle: 'GW',
      series: [{ key: 'GW', label: 'GW' }],
      rows: capCarriers.map(function (c) { return { label: c, GW: round(cap.capByCarrier[c] / 1000, 3) }; }),
    };
    var capYearRows = capacityByYearRows(cap.fleet, capCarriers);
    var capYearBar = capYearRows ? {
      kind: 'bar', stacked: true, description: 'Installed capacity by carrier by year (GW)', xAxisTitle: 'year', yAxisTitle: 'GW',
      series: capCarriers.map(function (c) { return { key: c }; }), rows: capYearRows,
    } : null;

    var dispatchArea = {
      kind: 'area', stacked: true,
      description: 'Hourly dispatch by carrier (MW), snapshots ' + start + '–' + winEnd,
      xAxisTitle: 'snapshot', yAxisTitle: 'MW',
      series: carriers.map(function (c) { return { key: c }; }),
      rows: (function () { var rows = []; for (var h = start; h < winEnd; h++) { var row = { label: labels[h] }; carriers.forEach(function (c) { row[c] = round(carrierHourly[c][h], 2); }); rows.push(row); } return rows; })(),
    };
    var loadLine = {
      kind: 'line', description: 'System load (MW), snapshots ' + start + '–' + winEnd, xAxisTitle: 'snapshot', yAxisTitle: 'MW',
      series: [{ key: 'load', label: 'load (MW)' }],
      rows: (function () { var rows = []; for (var h = start; h < winEnd; h++) rows.push({ label: labels[h], load: round(loadHourly[h], 2) }); return rows; })(),
    };
    var smpLine = {
      kind: 'line', description: 'System price — SMP (KRW/MWh), snapshots ' + start + '–' + winEnd, xAxisTitle: 'snapshot', yAxisTitle: 'KRW/MWh',
      series: [{ key: 'smp', label: 'SMP' }],
      rows: (function () { var rows = []; for (var h = start; h < winEnd && h < smp.length; h++) rows.push({ label: labels[h], smp: round(smp[h], 1) }); return rows; })(),
    };
    var emisCum = 0;
    var emisArea = {
      kind: 'area', description: 'CO₂ emissions — cumulative (MtCO₂)', xAxisTitle: 'snapshot', yAxisTitle: 'MtCO₂',
      series: [{ key: 'co2', label: 'cumulative MtCO₂' }],
      rows: emisSeries.map(function (e, i) { emisCum += e; return { label: labels[i] || String(i), co2: round(emisCum / 1e6, 4) }; }),
    };
    var ndc = num(config.ndc_target_mt);
    var co2VsNdc = (ndc > 0) ? {
      kind: 'bar', description: 'CO₂ vs NDC target (MtCO₂)', yAxisTitle: 'MtCO₂',
      series: [{ key: 'MtCO2', label: 'MtCO₂' }],
      rows: [{ label: 'this run', MtCO2: totalCO2Mt }, { label: 'NDC target', MtCO2: round(ndc, 3) }],
    } : null;
    var ldcRows = loadHourly.slice().sort(function (a, b) { return b - a; });
    var ldcLine = {
      kind: 'line', description: 'Load-duration curve (MW)', xAxisTitle: 'hours (sorted)', yAxisTitle: 'MW',
      series: [{ key: 'load', label: 'load (MW)' }],
      rows: ldcRows.map(function (v, i) { return { label: String(i), load: round(v, 2) }; }),
    };
    var flowMap = {
      kind: 'map', description: 'Inter-region net flow (' + unitLabel + ') — pie = generation mix, line = net flow',
      nodes: mapNodes, edges: mapEdges,
    };

    // ── Tables ───────────────────────────────────────────────────────────────
    var genTable = carriers.map(function (c) {
      return { carrier: c, ['energy_' + unitLabel]: E(carrierEnergy[c]), share_pct: round(totalGenMWh > 0 ? carrierEnergy[c] / totalGenMWh * 100 : 0, 2) };
    }).sort(function (x, y) { return y['energy_' + unitLabel] - x['energy_' + unitLabel]; });
    var capTable = capCarriers.map(function (c) { return { carrier: c, capacity_GW: round(cap.capByCarrier[c] / 1000, 3) }; })
      .sort(function (x, y) { return y.capacity_GW - x.capacity_GW; });
    var emisByCarrier = (result.emissionsBreakdown && result.emissionsBreakdown.byCarrier) || [];
    var emisTable = emisByCarrier.map(function (e) { return { carrier: e.carrier || e.label, MtCO2: round(num(e.emissions != null ? e.emissions : e.value) / 1e6, 4) }; });
    var adequacyTable = [
      { metric: 'Peak demand (MW)', value: round(peakDemand, 1) },
      { metric: 'Installed capacity (MW)', value: round(cap.totalCapMW, 1) },
      { metric: 'Reserve margin (%)', value: reserveMargin },
    ];

    // ── CSV stash for download ───────────────────────────────────────────────
    var aggSections = [
      { title: 'Generation by carrier (' + unitLabel + ')', rows: genTable },
      { title: 'Installed capacity by carrier (GW)', rows: capTable },
      capYearRows ? { title: 'Capacity by carrier by year (GW)', rows: capYearRows } : null,
      emisTable.length ? { title: 'Emissions by carrier (MtCO₂)', rows: emisTable } : null,
      { title: 'Inter-region net flow (' + unitLabel + ')', rows: flowRows },
      { title: 'Adequacy', rows: adequacyTable },
    ].filter(Boolean);
    var aggParts = [];
    aggSections.forEach(function (s) { if (s.rows && s.rows.length) { aggParts.push('# ' + s.title); aggParts.push(csvFromRows(s.rows)); aggParts.push(''); } });
    if (typeof window !== 'undefined') {
      window.__rsa_export = { filename: 'scenario_analytics_' + unitLabel + '.csv', csv: aggParts.join('\n') };
    }

    // ── Output (KPIs first, then charts, then tables) ────────────────────────
    var out = {};
    out['Total generation (' + unitLabel + ')'] = E(totalGenMWh);
    out['Renewable share (%)'] = rePct;
    out['Total CO₂ (MtCO₂)'] = totalCO2Mt;
    out['Emission factor (gCO₂/kWh)'] = emissionFactor;
    out['Average SMP (KRW/MWh)'] = smpAvg;
    out['Zero-price hours (%)'] = zeroPricePct;
    out['Peak demand (MW)'] = round(peakDemand, 1);
    out['Reserve margin (%)'] = reserveMargin;
    out['Renewable curtailment (%)'] = curtailPct;

    out['Generation mix'] = genMixDonut;
    out['Installed capacity by carrier (GW)'] = capBar;
    if (capYearBar) out['Capacity by carrier by year (GW)'] = capYearBar;
    out['Hourly dispatch by carrier (MW)'] = dispatchArea;
    out['System load over window (MW)'] = loadLine;
    out['System price — SMP'] = smpLine;
    out['CO₂ emissions (cumulative)'] = emisArea;
    if (co2VsNdc) out['CO₂ vs NDC target'] = co2VsNdc;
    out['Inter-region flow map'] = flowMap;
    out['Load-duration curve'] = ldcLine;

    out['Generation by carrier — table'] = genTable;
    out['Installed capacity — table'] = capTable;
    if (emisTable.length) out['Emissions by carrier — table'] = emisTable;
    out['Inter-region flow — table'] = flowRows;
    out['Adequacy — table'] = adequacyTable;

    return out;
  },

  // Download the aggregated tables (stashed on window by analyze) as one CSV.
  downloadAnalytics: function downloadAnalytics(config) {
    var store = (typeof window !== 'undefined') ? window.__rsa_export : null;
    if (!store || !store.csv) {
      return { ok: false, message: 'Nothing to export yet — run the model and open the Output tab first.' };
    }
    try {
      var blob = new Blob([store.csv], { type: 'text/csv;charset=utf-8;' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = store.filename || 'scenario_analytics.csv';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
      return { ok: true, message: 'Downloaded ' + (store.filename || 'scenario_analytics.csv') };
    } catch (e) {
      return { ok: false, message: 'Download failed: ' + (e && e.message ? e.message : String(e)) };
    }
  },
};
