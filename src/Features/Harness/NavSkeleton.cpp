#include "NavSkeleton.hpp"

#include <algorithm>
#include <chrono>
#include <climits>
#include <cmath>
#include <queue>
#include <unordered_map>

#include "BspFilePanelSource.hpp"
#include "Entity.hpp"
#include "Features/EntityList.hpp"
#include "Harness.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Offsets.hpp"
#include "Utils/SDK/Trace.hpp"

namespace {
// Flood lattice. Climb between neighbor cells is capped at engine step height
// on flat ground, but at a full slope-rise when either cell is inclined (a
// walkable-limit 45.57deg slope rises ~33u per 32u cell; a 27.9deg stair ramp
// ~17u). Distinct stacked floors in one column are >=72u apart (hull height),
// so kZSeparate splits them unambiguously.
constexpr float kCell = NavSkeleton::kCellSize;
constexpr float kLift = 2.0f;
constexpr float kWalkFlat = 8.0f;  // |dz| <= this: same level
constexpr float kStepClimb = 18.0f;
constexpr float kSlopeClimb = 34.0f;
constexpr float kMaxDrop = 128.0f;
constexpr float kFlatNz = 0.95f;
constexpr float kZSeparate = 36.0f;
constexpr uint32_t kMaxCells = 100000;
constexpr int kRunSpan = 2;  // clusters at most this many cells across their
                             // narrow axis chain into connector runs

// Route costs (units of path length) and the goal's actionable envelope: a
// stand cell counts as arrival when the target is within arm's reach of the
// body standing there.
constexpr float kDropExtra = 64.0f;  // prefer stairs over a comparable ledge
constexpr float kReachXy = 64.0f;
constexpr float kReachUp = 88.0f;    // target at most this far above the floor
constexpr float kReachDown = 16.0f;  // ... or this far below it
constexpr float kInf = 1e30f;

class SkipPlayerAndHeld : public CTraceFilterSimple {
 public:
  const void* held = nullptr;
  bool ShouldHitEntity(void* ent, int mask) override {
    if (held && ent == held) return false;
    return CTraceFilterSimple::ShouldHitEntity(ent, mask);
  }
};

const void* HeldPropOf(ServerEnt* pl) {
  if (!pl || !entityList) return nullptr;
  CBaseHandle h = pl->field<CBaseHandle>("m_hAttachedObject");
  return h ? entityList->LookupEntity(h) : nullptr;
}
}  // namespace

uint64_t NavSkeleton::ColKey(int cx, int cy) {
  return (uint64_t)(uint32_t)cx << 32 | (uint32_t)cy;
}

uint32_t NavSkeleton::CellAt(int cx, int cy, float z) const {
  auto it = columns_.find(ColKey(cx, cy));
  if (it == columns_.end()) return kNoCell;
  for (uint32_t i : it->second)
    if (std::fabs(cells_[i].z - z) < kZSeparate) return i;
  return kNoCell;
}

void NavSkeleton::Build(const std::string& mapName) {
  gates_.clear();
  ServerEnt* pl = server ? server->GetPlayer(1) : nullptr;
  std::vector<Vector> seeds;
  if (pl) {  // Flood needs the player's hull; don't parse the .bsp without one
    seeds.push_back(pl->abs_origin());
    if (!harness ||
        harness->obsMode.load() != portal2_harness::OBS_EGOCENTRIC) {
      for (const FloorSurface& fs : EnumerateFloorSurfaces(mapName))
        seeds.push_back(Vector{(fs.mins.x + fs.maxs.x) * 0.5f,
                               (fs.mins.y + fs.maxs.y) * 0.5f, fs.z});
    }
  }
  Flood(seeds);
  // Direct button->mover wirings annotate the gates; button->relay->mover
  // chains stay unresolved here (transitive inference is the sidecar's job).
  if (!gates_.empty())
    for (const IoLink& l : EnumerateIoLinks(mapName))
      if (l.srcClass.find("button") != std::string::npos)
        for (Gate& g : gates_)
          if (g.button.empty() && g.mover == l.target) g.button = l.src;
}

// Seeded BFS over the lattice: a cell exists iff the standing player hull
// rests there (down-ray finds a walkable-slope floor, zero-length hull fits
// above it), an edge iff a swept hull passes between neighbor centers at the
// higher floor. The trace is the walkability authority; BSP floor faces only
// seed it. Movers are traced at their live pose. Main thread.
void NavSkeleton::Flood(const std::vector<Vector>& seeds) {
  cells_.clear();
  clusters_.clear();
  clusterEdges_.clear();
  columns_.clear();
  floodMs_ = 0;
  floodCapped_ = false;
  ServerEnt* pl = server ? server->GetPlayer(1) : nullptr;
  if (!pl || !engine) return;
  auto t0 = std::chrono::steady_clock::now();

  Vector hmin = pl->collision().OBBMins();
  Vector hmax = pl->collision().OBBMaxs();
  hmax.z = std::max(hmax.z, 72.0f);  // standing hull even if built ducked
  SkipPlayerAndHeld filter;
  filter.SetPassEntity(pl);
  filter.held = HeldPropOf(pl);

  auto center = [](int c) { return c * kCell + kCell * 0.5f; };

  // A box on a slope rests on its uphill corner, above the center-ray hit by
  // up to half-width * slope gradient; the fit and the link sweep must sit
  // that high or any incline past ~7deg reads startsolid.
  float halfW = (hmax.x - hmin.x) * 0.5f;
  auto hullLift = [halfW](float nz) {
    return kLift + halfW * std::sqrt(2.0f * (1.0f - nz * nz)) / nz;
  };

  // Cells resting on a named brush entity (stairs, lifts, flip panels) carry
  // a gate: the flood already traces the mover's live pose, so the gate is
  // annotation (which mover, which button), not a plan-time filter. Named
  // movable props are not map machinery and stay gate-free.
  std::unordered_map<std::string, uint32_t> gateOf;
  auto moverGate = [&](void* ent) -> uint32_t {
    if (!ent) return 0;
    const char* nm = server->GetEntityName(ent);
    if (!nm || !*nm) return 0;
    const char* mdl = SE(ent)->field<char*>("m_ModelName");
    if (!mdl || mdl[0] != '*') return 0;
    auto it = gateOf.find(nm);
    if (it == gateOf.end()) {
      gates_.push_back(Gate{nm, SE(ent)->abs_origin().z, {}});
      it = gateOf.emplace(nm, (uint32_t)gates_.size()).first;
    }
    return it->second;
  };

  auto probe = [&](int cx, int cy, float fromZ, float* z, float* nz,
                   uint32_t* gate) {
    Vector top{center(cx), center(cy), fromZ + kSlopeClimb + kLift};
    QAngle down{90, 0, 0};
    CGameTrace tr;
    if (!engine->Trace(top, down, kSlopeClimb + kMaxDrop + 4.0f,
                       MASK_PLAYERSOLID, filter, tr))
      return false;
    if (tr.startsolid || tr.plane.normal.z < 0.7f) return false;
    CGameTrace liq;  // goo/water above the floor: lethal, not walkable
    if (engine->Trace(top, down, kSlopeClimb + kMaxDrop + 4.0f, MASK_WATER,
                      filter, liq) &&
        liq.endpos.z > tr.endpos.z)
      return false;
    Vector at{center(cx), center(cy),
              tr.endpos.z + hullLift(tr.plane.normal.z)};
    CGameTrace hull;
    float resolvedZ = tr.endpos.z;
    float resolvedNz = tr.plane.normal.z;
    void* resolvedEnt = tr.m_pEnt;
    if (engine->TraceHull(at, at, hmin, hmax, MASK_PLAYERSOLID, filter, hull)) {
      Vector hi{center(cx), center(cy), tr.endpos.z + kStepClimb + kLift};
      Vector lo{center(cx), center(cy), tr.endpos.z};
      CGameTrace stepDown;
      if (!engine->TraceHull(hi, lo, hmin, hmax, MASK_PLAYERSOLID, filter,
                             stepDown) ||
          stepDown.startsolid || stepDown.allsolid ||
          stepDown.plane.normal.z < 0.7f ||
          stepDown.endpos.z - tr.endpos.z > kStepClimb)
        return false;
      Vector lifted{center(cx), center(cy),
                    stepDown.endpos.z + hullLift(stepDown.plane.normal.z)};
      CGameTrace recheck;
      if (engine->TraceHull(lifted, lifted, hmin, hmax, MASK_PLAYERSOLID,
                            filter, recheck))
        return false;
      resolvedZ = stepDown.endpos.z;
      resolvedNz = stepDown.plane.normal.z;
      resolvedEnt = stepDown.m_pEnt;
    }
    *z = resolvedZ;
    *nz = resolvedNz;
    *gate = moverGate(resolvedEnt);
    return true;
  };
  auto add = [&](int cx, int cy, float z, float nz, uint32_t gate) {
    FloodCell fc{cx, cy, z, nz};
    fc.gate = gate;
    cells_.push_back(fc);
    columns_[ColKey(cx, cy)].push_back((uint32_t)cells_.size() - 1);
    return (uint32_t)cells_.size() - 1;
  };

  auto seedAt = [&](int cx, int cy, float fromZ) {
    float z, nz;
    uint32_t g;
    if (!probe(cx, cy, fromZ, &z, &nz, &g)) return false;
    if (CellAt(cx, cy, z) == kNoCell) add(cx, cy, z, nz, g);
    return true;
  };

  for (size_t si = 0; si < seeds.size(); ++si) {
    const Vector& s = seeds[si];
    int cx = (int)std::floor(s.x / kCell), cy = (int)std::floor(s.y / kCell);
    if (seedAt(cx, cy, s.z)) continue;
    // In egocentric mode seeds holds only the player's origin; if their cell
    // center clips a nearby wall/prop, fall back to reachable 8-neighbors.
    if (si != 0) continue;
    for (int dy = -1; dy <= 1; ++dy) {
      for (int dx = -1; dx <= 1; ++dx) {
        if (!dx && !dy) continue;
        int nx = cx + dx, ny = cy + dy;
        float z, nz;
        uint32_t g;
        if (!probe(nx, ny, s.z, &z, &nz, &g)) continue;
        float dz = s.z - z;
        if (dz < -kStepClimb || dz > kMaxDrop) continue;
        float checkZ = std::max(s.z, z) + 36.0f;
        CGameTrace los;
        if (engine->TraceHull(Vector{s.x, s.y, checkZ},
                              Vector{center(nx), center(ny), checkZ},
                              Vector{-2.0f, -2.0f, -2.0f},
                              Vector{2.0f, 2.0f, 2.0f}, MASK_PLAYERSOLID,
                              filter, los))
          continue;
        if (CellAt(nx, ny, z) == kNoCell) add(nx, ny, z, nz, g);
      }
    }
  }

  static const int DX[4] = {1, -1, 0, 0}, DY[4] = {0, 0, 1, -1};
  for (uint32_t i = 0; i < cells_.size(); ++i) {
    if (cells_.size() >= kMaxCells) {
      floodCapped_ = true;
      break;
    }
    FloodCell c = cells_[i];  // add() below reallocates cells_
    for (int d = 0; d < 4; ++d) {
      if (c.walkMask & 1 << d) continue;  // linked when the neighbor expanded
      int nx = c.cx + DX[d], ny = c.cy + DY[d];
      float z, nz;
      uint32_t g;
      if (!probe(nx, ny, c.z, &z, &nz, &g)) continue;
      float dz = z - c.z;
      float climb = c.nz > kFlatNz && nz > kFlatNz ? kStepClimb : kSlopeClimb;
      bool walk = std::fabs(dz) <= climb;
      if (!walk && (dz > 0 || -dz > kMaxDrop)) continue;
      float sz = std::max(c.z + hullLift(c.nz), z + hullLift(nz));
      Vector from{center(c.cx), center(c.cy), sz};
      Vector to{center(nx), center(ny), sz};
      CGameTrace sweep;
      if (engine->TraceHull(from, to, hmin, hmax, MASK_PLAYERSOLID, filter,
                            sweep))
        continue;
      uint32_t found = CellAt(nx, ny, z);
      uint32_t ni = found != kNoCell ? found : add(nx, ny, z, nz, g);
      if (walk) {
        if (cells_[ni].nbr[d ^ 1] != kNoCell) continue;
        cells_[i].walkMask |= 1 << d;
        cells_[i].nbr[d] = ni;
        cells_[ni].walkMask |= 1 << (d ^ 1);
        cells_[ni].nbr[d ^ 1] = i;
      } else {
        cells_[i].dropMask |= 1 << d;
        cells_[i].nbr[d] = ni;
      }
    }
  }
  Cluster();
  floodMs_ = std::chrono::duration<float, std::milli>(
                 std::chrono::steady_clock::now() - t0)
                 .count();
}

// Collapse cells into the legible graph: flat walk links (|dz| <= kWalkFlat)
// union into level clusters, then crossing links whose pass-1 clusters are
// BOTH narrow union transitively — a staircase of treads or a chain of ramp
// cells becomes one connector run, but runs never absorb into a level.
// Narrowness is the cluster's narrow-axis span (a tread stays narrow however
// wide the stair), judged pre-merge by design. Crossing links become typed
// directed cluster edges, deduped per (from, to, type); the first crossing's
// via and gate win (both advisory). An edge is gated iff either crossing
// cell rests on a mover.
void NavSkeleton::Cluster() {
  clusters_.clear();
  clusterEdges_.clear();
  if (cells_.empty()) return;

  std::vector<uint32_t> parent(cells_.size());
  for (uint32_t i = 0; i < parent.size(); ++i) parent[i] = i;
  auto root = [&](uint32_t v) {
    while (parent[v] != v) v = parent[v] = parent[parent[v]];
    return v;
  };
  auto join = [&](uint32_t a, uint32_t b) { parent[root(a)] = root(b); };

  for (uint32_t i = 0; i < cells_.size(); ++i)
    for (int d = 0; d < 4; ++d)
      if (cells_[i].walkMask & 1 << d) {
        uint32_t j = cells_[i].nbr[d];
        if (std::fabs(cells_[j].z - cells_[i].z) <= kWalkFlat) join(i, j);
      }

  std::vector<int> x0(cells_.size(), INT_MAX), x1(cells_.size(), INT_MIN);
  std::vector<int> y0(cells_.size(), INT_MAX), y1(cells_.size(), INT_MIN);
  for (uint32_t i = 0; i < cells_.size(); ++i) {
    uint32_t r = root(i);
    x0[r] = std::min(x0[r], cells_[i].cx);
    x1[r] = std::max(x1[r], cells_[i].cx);
    y0[r] = std::min(y0[r], cells_[i].cy);
    y1[r] = std::max(y1[r], cells_[i].cy);
  }
  auto narrow = [&](uint32_t r) {
    return std::min(x1[r] - x0[r], y1[r] - y0[r]) < kRunSpan;
  };
  for (uint32_t i = 0; i < cells_.size(); ++i)
    for (int d = 0; d < 4; ++d)
      if (cells_[i].walkMask & 1 << d) {
        uint32_t ri = root(i), rj = root(cells_[i].nbr[d]);
        if (ri != rj && narrow(ri) && narrow(rj)) join(ri, rj);
      }

  std::unordered_map<uint32_t, uint32_t> idOf;
  for (uint32_t i = 0; i < cells_.size(); ++i) {
    FloodCell& c = cells_[i];
    float x0 = c.cx * kCell, y0 = c.cy * kCell;
    uint32_t r = root(i);
    auto it = idOf.find(r);
    if (it == idOf.end()) {
      it = idOf.emplace(r, (uint32_t)clusters_.size()).first;
      clusters_.push_back(CellCluster{(uint32_t)clusters_.size(), 0, c.z, c.z,
                                      Vector{x0, y0, c.z},
                                      Vector{x0 + kCell, y0 + kCell, c.z}});
    }
    CellCluster& cl = clusters_[it->second];
    cl.cells++;
    cl.zMin = std::min(cl.zMin, c.z);
    cl.zMax = std::max(cl.zMax, c.z);
    cl.mins.x = std::min(cl.mins.x, x0);
    cl.mins.y = std::min(cl.mins.y, y0);
    cl.mins.z = std::min(cl.mins.z, c.z);
    cl.maxs.x = std::max(cl.maxs.x, x0 + kCell);
    cl.maxs.y = std::max(cl.maxs.y, y0 + kCell);
    cl.maxs.z = std::max(cl.maxs.z, c.z);
    c.cluster = it->second;
  }

  std::unordered_map<uint64_t, bool> seen;
  auto emit = [&](uint32_t from, uint32_t to, uint8_t type, const Vector& via,
                  uint32_t gate) {
    uint64_t key = ((uint64_t)from << 34) | ((uint64_t)to << 4) | type;
    if (seen.emplace(key, true).second)
      clusterEdges_.push_back(Edge{from, to, type, via, gate});
  };
  for (const FloodCell& c : cells_)
    for (int d = 0; d < 4; ++d) {
      if (!((c.walkMask | c.dropMask) & 1 << d)) continue;
      const FloodCell& n = cells_[c.nbr[d]];
      if (n.cluster == c.cluster) continue;
      // walk links at |dz| <= kWalkFlat never cross clusters (pass 1 joins
      // them), so a crossing walk link is always a step
      float dz = n.z - c.z;
      uint8_t type = c.dropMask & 1 << d ? DROP : dz > 0 ? STEP_UP : STEP_DOWN;
      Vector via{(c.cx + n.cx + 1) * kCell * 0.5f,
                 (c.cy + n.cy + 1) * kCell * 0.5f, std::max(c.z, n.z)};
      emit(c.cluster, n.cluster, type, via, c.gate ? c.gate : n.gate);
    }
}

// Single-source shortest path over the whole flood (walk links symmetric,
// drops directed), then two-tier goal resolution: the cheapest reachable
// cell inside the target's actionable envelope wins (SUCCESS); with none,
// the reachable cell nearest the target is its projection and the plan
// walks there anyway (REACHED_PROJECTION + residuals). The cluster graph is
// the legible/annotation layer; routing runs on cells.
NavSkeleton::PlanResult NavSkeleton::Plan(const Vector& start,
                                          const Vector& target) const {
  PlanResult r;
  r.target = target;
  r.standPos = start;
  if (cells_.empty()) {
    r.blockReason = NO_FLOOR;
    return r;
  }

  auto centerOf = [this](uint32_t i) {
    const FloodCell& c = cells_[i];
    return Vector{(c.cx + 0.5f) * kCell, (c.cy + 0.5f) * kCell, c.z};
  };

  // start = the feet's own column when it holds a standable cell (grounded,
  // on a prop, or airborne over it); neighbor columns only back it up,
  // scored by 3D distance and never above the feet by more than a mountable
  // step (an adjacent ledge must not capture the start).
  int scx = (int)std::floor(start.x / kCell);
  int scy = (int)std::floor(start.y / kCell);
  uint32_t sc = kNoCell;
  float bestDz = kInf;
  if (auto it = columns_.find(ColKey(scx, scy)); it != columns_.end())
    for (uint32_t i : it->second) {
      float dz = start.z - cells_[i].z;  // positive: cell below the feet
      if (dz < -kSlopeClimb || dz > kMaxDrop) continue;
      if (std::fabs(dz) < bestDz) {
        bestDz = std::fabs(dz);
        sc = i;
      }
    }
  if (sc == kNoCell) {
    float best = kInf;
    for (int dy = -1; dy <= 1; ++dy)
      for (int dx = -1; dx <= 1; ++dx) {
        if (!dx && !dy) continue;
        auto it = columns_.find(ColKey(scx + dx, scy + dy));
        if (it == columns_.end()) continue;
        for (uint32_t i : it->second) {
          float dz = start.z - cells_[i].z;
          if (dz < -kStepClimb || dz > kMaxDrop) continue;
          Vector p = centerOf(i);
          float d = (p.x - start.x) * (p.x - start.x) +
                    (p.y - start.y) * (p.y - start.y) + dz * dz;
          if (d < best) {
            best = d;
            sc = i;
          }
        }
      }
  }
  if (sc == kNoCell) {
    r.blockReason = NO_FLOOR;
    return r;
  }

  std::vector<float> dist(cells_.size(), kInf);
  std::vector<uint32_t> prev(cells_.size(), kNoCell);
  using QE = std::pair<float, uint32_t>;
  std::priority_queue<QE, std::vector<QE>, std::greater<QE>> pq;
  dist[sc] = 0;
  pq.push({0, sc});
  while (!pq.empty()) {
    auto [d, i] = pq.top();
    pq.pop();
    if (d > dist[i]) continue;
    const FloodCell& c = cells_[i];
    for (int k = 0; k < 4; ++k) {
      if (!((c.walkMask | c.dropMask) & 1 << k)) continue;
      uint32_t j = c.nbr[k];
      float w = kCell + std::fabs(cells_[j].z - c.z) +
                (c.dropMask & 1 << k ? kDropExtra : 0.0f);
      if (d + w < dist[j]) {
        dist[j] = d + w;
        prev[j] = i;
        pq.push({dist[j], j});
      }
    }
  }

  uint32_t goal = kNoCell;
  bool actionable = false;  // does any actionable cell exist, reachable or not
  float bestToTarget = kInf;
  for (uint32_t i = 0; i < cells_.size(); ++i) {
    Vector p = centerOf(i);
    float dx = p.x - target.x, dy = p.y - target.y, dz = target.z - p.z;
    if (dx * dx + dy * dy > kReachXy * kReachXy || dz < -kReachDown ||
        dz > kReachUp)
      continue;
    actionable = true;
    if (dist[i] >= kInf)
      continue;  // in envelope but unreachable: counts for
                 // the SEVERED reason below, not as a goal
    // Closest reachable cell to the target wins (same metric as the projection
    // branch), so a walk ENDS beside the target -- picking the
    // cheapest-to-reach envelope cell instead parks the body at the near
    // boundary (~kReachXy off).
    float toTarget = dx * dx + dy * dy + dz * dz;
    if (toTarget < bestToTarget) {
      bestToTarget = toTarget;
      goal = i;
    }
  }
  if (goal != kNoCell) {
    r.code = SUCCESS;
    r.reached = true;
  } else {
    float best = kInf;
    for (uint32_t i = 0; i < cells_.size(); ++i) {
      if (dist[i] >= kInf) continue;
      Vector p = centerOf(i);
      float dx = p.x - target.x, dy = p.y - target.y, dz = p.z - target.z;
      float d3 = dx * dx + dy * dy + dz * dz;
      if (d3 < best) {
        best = d3;
        goal = i;
      }
    }
    r.code = REACHED_PROJECTION;
    // Every projection carries a reason; NO_FLOOR here means the target has
    // no stand cell within lateral reach anywhere (hovering over a gap).
    float dz = target.z - cells_[goal].z;
    r.blockReason = actionable         ? SEVERED
                    : dz > kReachUp    ? ABOVE_REACH
                    : dz < -kReachDown ? BELOW_REACH
                                       : NO_FLOOR;
  }

  Vector g = centerOf(goal);
  r.standPos = g;
  r.residualDxy = std::sqrt((target.x - g.x) * (target.x - g.x) +
                            (target.y - g.y) * (target.y - g.y));
  r.residualDz = target.z - g.z;
  if (engine && server && entityList) {
    ServerEnt* pl = server->GetPlayer(1);
    SkipPlayerAndHeld filter;
    filter.SetPassEntity(pl);
    filter.held = HeldPropOf(pl);
    Vector from{g.x, g.y, g.z + 8.0f};
    QAngle down{90.0f, 0.0f, 0.0f};
    CGameTrace tr;
    if (engine->Trace(from, down, 32.0f, MASK_PLAYERSOLID, filter, tr) &&
        tr.m_pEnt) {
      const CBaseHandle& h =
          static_cast<const IHandleEntity*>(tr.m_pEnt)->GetRefEHandle();
      int idx = h ? h.GetEntryIndex() : 0;
      if (idx > 0 && idx < Offsets::NUM_ENT_ENTRIES) {
        auto info = entityList->GetEntityInfoByIndex(idx);
        if (info && info->m_pEntity == tr.m_pEnt) {
          r.standSupportKey = (static_cast<uint32_t>(idx) << 16) |
                              static_cast<uint16_t>(h.GetSerialNumber());
          r.standSupportOrigin = SE(tr.m_pEnt)->abs_origin();
        }
      }
    }
  }

  std::vector<uint32_t> chain;
  for (uint32_t i = goal; i != kNoCell; i = prev[i]) chain.push_back(i);
  std::reverse(chain.begin(), chain.end());

  auto linkType = [this](uint32_t a, uint32_t b) -> uint8_t {
    const FloodCell& ca = cells_[a];
    for (int k = 0; k < 4; ++k) {
      if (ca.nbr[k] != b) continue;
      if (ca.dropMask & 1 << k) return DROP;
      float dz = cells_[b].z - ca.z;
      return std::fabs(dz) <= kWalkFlat ? WALK : dz > 0 ? STEP_UP : STEP_DOWN;
    }
    return WALK;
  };
  auto emit = [&](uint32_t i, uint8_t type) {
    r.steps.push_back(
        PlanStep{centerOf(i), cells_[i].z, type, cells_[i].cluster});
  };
  emit(chain[0], WALK);
  // a step per heading or travel-type change; straight same-type runs skip
  for (size_t k = 1; k < chain.size(); ++k) {
    uint8_t t = linkType(chain[k - 1], chain[k]);
    if (k + 1 < chain.size() && linkType(chain[k], chain[k + 1]) == t &&
        cells_[chain[k + 1]].cx - cells_[chain[k]].cx ==
            cells_[chain[k]].cx - cells_[chain[k - 1]].cx &&
        cells_[chain[k + 1]].cy - cells_[chain[k]].cy ==
            cells_[chain[k]].cy - cells_[chain[k - 1]].cy)
      continue;
    emit(chain[k], t);
  }
  return r;
}
