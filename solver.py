"""Gruppeneinteilung mit OR-Tools CP-SAT.

Enthält: Parameter, Einlesen/Validieren der Personen, Modellbau, Lösung, YAML-Export.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Any, Callable

import yaml
from ortools.sat.python import cp_model

DEFAULT_SCHWERPUNKTE = ["PM", "BC", "WR", "BG", "MU", "SP", "FR",
                        "IT", "EN", "EL", "LA", "bPM", "bBC", "bWR"]
DEFAULT_PFLICHT = ["PM", "BC", "WR", "SP", "IT", "BG", "MU"]
DEFAULT_PAARE = [["PM", "BC"], ["BG", "MU"], ["SP", "FR"], ["SP", "EN"], ["SP", "IT"]]

MAX_PERSONEN = 1500


class InputError(ValueError):
    """Eingabedaten sind unbrauchbar (fatal)."""


@dataclass
class Params:
    min_groesse: int = 18
    max_groesse: int = 22
    min_pro_schwerpunkt_gemischt: int = 8
    max_gruppen_pro_schwerpunkt: int = 3
    schwerpunkte: list[str] = field(default_factory=lambda: list(DEFAULT_SCHWERPUNKTE))
    pflicht_schwerpunkte: list[str] = field(default_factory=lambda: list(DEFAULT_PFLICHT))
    erlaubte_paare: list[list[str]] = field(default_factory=lambda: [list(p) for p in DEFAULT_PAARE])
    # Gewichte (Kosten, werden minimiert)
    kosten_prio1: int = 0
    kosten_prio2: int = 10
    kosten_prio3: int = 25
    kosten_keine_prio: int = 100
    strafe_gemischte_gruppe: int = 100   # pro gemischter Gruppe
    gewicht_kunst: int = 2               # pro Person der Minderheit je Gruppe
    strafe_kunst_klein: int = 25         # zusätzlich je Kunst-Option mit 1..kunst_klein_max Personen in einer Gruppe
    kunst_klein_max: int = 2
    belohnung_partner: int = 5           # pro erfüllter gegenseitiger Partnerwahl
    durchschnitt_groesse: int = 20       # Ziel für die durchschnittliche Gruppengrösse
    gewicht_durchschnitt: int = 5        # Strafe je Person Abweichung von (Ziel × Anzahl Gruppen) zur Gesamtzahl
    # Solver
    zeitlimit_s: int = 60
    worker: int = 8
    seed: int = 1

    @staticmethod
    def from_dict(d: dict[str, Any] | None) -> "Params":
        p = Params()
        for k, v in (d or {}).items():
            if hasattr(p, k) and v is not None:
                setattr(p, k, v)
        p.validate()
        return p

    def validate(self) -> None:
        ints = ["min_groesse", "max_groesse", "min_pro_schwerpunkt_gemischt",
                "max_gruppen_pro_schwerpunkt", "kosten_prio1", "kosten_prio2",
                "kosten_prio3", "kosten_keine_prio", "strafe_gemischte_gruppe",
                "gewicht_kunst", "strafe_kunst_klein", "kunst_klein_max", "belohnung_partner", "durchschnitt_groesse",
                "gewicht_durchschnitt", "zeitlimit_s", "worker", "seed"]
        for k in ints:
            try:
                setattr(self, k, int(getattr(self, k)))
            except (TypeError, ValueError):
                raise InputError(f"Parameter '{k}' muss eine ganze Zahl sein.")
        if not 1 <= self.min_groesse <= self.max_groesse:
            raise InputError("Es muss 1 ≤ Mindestgrösse ≤ Maximalgrösse gelten.")
        if self.max_gruppen_pro_schwerpunkt < 1:
            raise InputError("Max. Gruppen pro Schwerpunkt muss ≥ 1 sein.")
        if 2 * self.min_pro_schwerpunkt_gemischt > self.max_groesse:
            # gemischte Gruppen sind dann unmöglich – kein Fehler, aber sinnlos
            pass
        self.zeitlimit_s = max(1, min(self.zeitlimit_s, 3600))
        self.worker = max(1, min(self.worker, 250))
        self.schwerpunkte = _uniq([str(s).strip() for s in self.schwerpunkte if str(s).strip()])
        self.pflicht_schwerpunkte = [s for s in _uniq(map(str, self.pflicht_schwerpunkte))
                                     if s in self.schwerpunkte]
        paare = []
        for p in self.erlaubte_paare:
            if len(p) == 2 and p[0] != p[1] and p[0] in self.schwerpunkte and p[1] in self.schwerpunkte:
                if sorted(p) not in [sorted(q) for q in paare]:
                    paare.append([str(p[0]), str(p[1])])
        self.erlaubte_paare = paare


def _uniq(it):
    out = []
    for x in it:
        if x not in out:
            out.append(x)
    return out


# ---------------------------------------------------------------- Eingabe

@dataclass
class Person:
    idx: int
    email: str
    name: str
    prios: list[str]          # bereinigt, bis zu 3 Einträge (nur bekannte Schwerpunkte)
    gleichwertig: bool
    kunst: str | None
    partner_raw: list[str]
    extra: dict = field(default_factory=dict)


def _truthy(v) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    return str(v).strip().lower() in {"1", "true", "yes", "ja", "j", "y", "wahr", "x"}


def parse_people(text: str, schwerpunkte: list[str]):
    """Gibt (personen, kunst_werte, issues, edges) zurück.

    issues: Liste von dicts {level: 'error'|'warn', code, email, text}
    edges: gültige gegenseitige Partnerpaare als (idx_a, idx_b)
    """
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise InputError(f"YAML konnte nicht gelesen werden: {e}")
    if isinstance(data, dict):
        for key in ("personen", "persons", "people", "teilnehmer"):
            if key in data:
                data = data[key]
                break
    if not isinstance(data, list):
        raise InputError("Die YAML-Datei muss eine Liste von Personen enthalten "
                         "(oder ein Objekt mit dem Schlüssel 'personen').")
    if not data:
        raise InputError("Die Personenliste ist leer.")
    if len(data) > MAX_PERSONEN:
        raise InputError(f"Zu viele Personen (max. {MAX_PERSONEN}).")

    issues: list[dict] = []

    def warn(code, email, msg, level="warn"):
        issues.append({"level": level, "code": code, "email": email, "text": msg})

    known = {s.lower(): s for s in schwerpunkte}
    people: list[Person] = []
    seen: dict[str, int] = {}
    for n, row in enumerate(data, 1):
        if not isinstance(row, dict):
            raise InputError(f"Eintrag {n} ist kein Objekt.")
        email = str(row.get("email") or "").strip().lower()
        if not email:
            raise InputError(f"Eintrag {n} hat keinen 'email'-Schlüssel.")
        if email in seen:
            raise InputError(f"E-Mail '{email}' kommt mehrfach vor (Eintrag {seen[email]} und {n}).")
        seen[email] = n
        name = str(row.get("name") or " ".join(
            str(row.get(k)) for k in ("vorname", "nachname") if row.get(k))).strip()
        prios: list[str] = []
        for k in ("prio1", "prio2", "prio3"):
            v = row.get(k)
            if v is None or str(v).strip() == "":
                continue
            raw = str(v).strip()
            canon = known.get(raw.lower())
            if canon is None:
                warn("unbekannter_schwerpunkt", email, f"{k}='{raw}' ist kein bekannter Schwerpunkt – ignoriert.")
            elif canon in prios:
                warn("doppelte_prio", email, f"{k}='{raw}' wurde bereits gewählt – ignoriert.")
            else:
                prios.append(canon)
        if not prios:
            warn("keine_prio", email, "Keine gültige Priorität angegeben.")
        kunst = row.get("kunst")
        kunst = None if kunst is None or str(kunst).strip() == "" else str(kunst).strip()
        partner = []
        for k in ("partner1", "partner2"):
            v = row.get(k)
            if v is not None and str(v).strip():
                partner.append(str(v).strip().lower())
        people.append(Person(n - 1, email, name, prios, _truthy(row.get("gleichwertig")), kunst, partner))

    # Kunst: genau zwei Optionen
    kunst_werte = _uniq([p.kunst for p in people if p.kunst])
    if len(kunst_werte) > 2:
        warn("kunst_optionen", "", f"Mehr als zwei 'kunst'-Optionen gefunden ({', '.join(kunst_werte)}). "
             "Nur die ersten zwei werden berücksichtigt.")
        kunst_werte = kunst_werte[:2]
    for p in people:
        if p.kunst is None:
            warn("kunst_fehlt", p.email, "Keine 'kunst'-Wahl angegeben.")
        elif p.kunst not in kunst_werte:
            warn("kunst_ignoriert", p.email, f"'kunst'='{p.kunst}' wird nicht berücksichtigt.")
            p.kunst = None

    # Partnerwahlen
    by_email = {p.email: p for p in people}
    mutual: set[tuple[int, int]] = set()
    for p in people:
        if len(set(p.partner_raw)) < len(p.partner_raw):
            warn("partner_doppelt", p.email, "partner1 und partner2 sind identisch.")
        for q_mail in _uniq(p.partner_raw):
            q = by_email.get(q_mail)
            if q_mail == p.email:
                warn("partner_selbst", p.email, "Wählt sich selbst als Partner – ignoriert.")
            elif q is None:
                warn("partner_unbekannt", p.email, f"Partner '{q_mail}' ist nicht in der Liste – ignoriert.")
            elif p.email not in q.partner_raw:
                warn("partner_einseitig", p.email, f"Partnerwahl '{q_mail}' ist nicht gegenseitig – ignoriert.")
            else:
                mutual.add((min(p.idx, q.idx), max(p.idx, q.idx)))

    # Zusammenhangskomponenten: > 3 Personen → komplett ignorieren
    parent = list(range(len(people)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in mutual:
        parent[find(a)] = find(b)
    comps: dict[int, list[int]] = {}
    for a, b in mutual:
        comps.setdefault(find(a), [])
    for a, b in mutual:
        for x in (a, b):
            if x not in comps[find(a)]:
                comps[find(a)].append(x)
    edges: list[tuple[int, int]] = []
    for root, members in comps.items():
        if len(members) > 3:
            mails = ", ".join(people[m].email for m in sorted(members))
            warn("partner_zu_gross", people[sorted(members)[0]].email,
                 f"Partnernetz mit {len(members)} Personen (>3) wird vollständig ignoriert: {mails}")
    for a, b in sorted(mutual):
        if len(comps[find(a)]) <= 3:
            edges.append((a, b))
    return people, kunst_werte, issues, edges


# ---------------------------------------------------------------- Modell

def _rank_cost(p: Person, focus: str, prm: Params) -> int:
    c = [prm.kosten_prio1, prm.kosten_prio2, prm.kosten_prio3]
    if p.gleichwertig:
        c[1] = c[0]
    if focus in p.prios:
        return c[p.prios.index(focus)]
    return prm.kosten_keine_prio


def _rank(p: Person, focus: str) -> int:
    """1..3 oder 0 (keine Prio)."""
    return p.prios.index(focus) + 1 if focus in p.prios else 0


class _CB(cp_model.CpSolverSolutionCallback):
    def __init__(self, on_progress: Callable[[dict], None] | None):
        super().__init__()
        self.t0 = time.time()
        self.on_progress = on_progress

    def on_solution_callback(self):
        if self.on_progress:
            self.on_progress({
                "t": round(time.time() - self.t0, 1),
                "objective": self.ObjectiveValue(),
                "bound": self.BestObjectiveBound(),
            })


def solve(people: list[Person], kunst_werte: list[str], edges: list[tuple[int, int]],
          prm: Params, on_progress=None, solver_holder: dict | None = None) -> dict:
    N = len(people)
    if N < prm.min_groesse:
        return {"status": "infeasible",
                "message": f"Nur {N} Personen, aber Mindestgruppengrösse ist {prm.min_groesse}."}
    foci = prm.schwerpunkte
    demand = {f: sum(1 for p in people if f in p.prios) for f in foci}
    max_total = N // prm.min_groesse
    n_slots_per = min(prm.max_gruppen_pro_schwerpunkt, max_total)

    # Slots ("mögliche Gruppen")
    slots: list[dict] = []
    for f in foci:
        if f in prm.pflicht_schwerpunkte or demand[f] >= prm.min_groesse:
            for k in range(n_slots_per):
                slots.append({"foci": (f,), "k": k})
    for a, b in prm.erlaubte_paare:
        m = prm.min_pro_schwerpunkt_gemischt
        if (demand[a] >= m and demand[b] >= m and 2 * m <= prm.max_groesse
                and sum(1 for p in people if a in p.prios or b in p.prios) >= prm.min_groesse):
            for k in range(n_slots_per):
                slots.append({"foci": (a, b), "k": k})
    S = len(slots)

    model = cp_model.CpModel()
    x = [[model.NewBoolVar(f"x_{i}_{s}") for s in range(S)] for i in range(N)]
    y: dict[tuple[int, int, int], cp_model.IntVar] = {}
    active = [model.NewBoolVar(f"a_{s}") for s in range(S)]
    obj: list = []

    for i in range(N):
        model.AddExactlyOne(x[i])

    for s, sl in enumerate(slots):
        size = sum(x[i][s] for i in range(N))
        model.Add(size >= prm.min_groesse * active[s])
        model.Add(size <= prm.max_groesse * active[s])
        sl["size"] = size
        if len(sl["foci"]) == 1:
            f = sl["foci"][0]
            for i in range(N):
                c = _rank_cost(people[i], f, prm)
                if c:
                    obj.append(c * x[i][s])
        else:
            for i in range(N):
                ys = []
                for side, f in enumerate(sl["foci"]):
                    v = model.NewBoolVar(f"y_{i}_{s}_{side}")
                    y[(i, s, side)] = v
                    ys.append(v)
                    c = _rank_cost(people[i], f, prm)
                    if c:
                        obj.append(c * v)
                model.Add(sum(ys) == x[i][s])
            for side in range(2):
                model.Add(sum(y[(i, s, side)] for i in range(N)) >= prm.min_pro_schwerpunkt_gemischt * active[s])
            if prm.strafe_gemischte_gruppe:
                obj.append(prm.strafe_gemischte_gruppe * active[s])

    # Symmetriebrechung
    for s in range(S - 1):
        if slots[s]["foci"] == slots[s + 1]["foci"]:
            model.Add(active[s] >= active[s + 1])
            model.Add(slots[s]["size"] >= slots[s + 1]["size"])

    # Durchschnittliche Gruppengrösse: |N - Ziel × Anzahl Gruppen| bestrafen
    if prm.gewicht_durchschnitt and prm.durchschnitt_groesse > 0:
        dev = model.NewIntVar(0, N + prm.durchschnitt_groesse * max(S, 1), "dev_avg")
        diff = N - prm.durchschnitt_groesse * sum(active)
        model.Add(dev >= diff)
        model.Add(dev >= -diff)
        obj.append(prm.gewicht_durchschnitt * dev)

    # Gruppen je Schwerpunkt
    for f in foci:
        idx = [s for s, sl in enumerate(slots) if f in sl["foci"]]
        if not idx:
            continue
        model.Add(sum(active[s] for s in idx) <= prm.max_gruppen_pro_schwerpunkt)
        if f in prm.pflicht_schwerpunkte:
            model.Add(sum(active[s] for s in idx) >= 1)

    # Kunst: möglichst homogene Gruppen (Minderheit minimieren) – aber nur für Gruppen,
    # deren Schwerpunkt in mindestens zwei aktiven Gruppen vorkommt.
    if prm.gewicht_kunst and len(kunst_werte) == 2:
        A = [i for i, p in enumerate(people) if p.kunst == kunst_werte[0]]
        B = [i for i, p in enumerate(people) if p.kunst == kunst_werte[1]]
        M = prm.max_groesse
        multi: dict[str, cp_model.IntVar] = {}
        for f in foci:
            idx = [s for s, sl in enumerate(slots) if f in sl["foci"]]
            if len(idx) >= 2:
                v = model.NewBoolVar(f"multi_{f}")
                # v = 1 erzwungen, sobald >= 2 Gruppen mit f aktiv sind
                model.Add(sum(active[s] for s in idx) <= 1 + len(idx) * v)
                multi[f] = v
        for s, sl in enumerate(slots):
            fs = [multi[f] for f in sl["foci"] if f in multi]
            if not fs:
                continue
            nA = sum(x[i][s] for i in A)
            nB = sum(x[i][s] for i in B)
            m = model.NewIntVar(0, M, f"min_{s}")
            c = model.NewIntVar(0, M, f"kc_{s}")
            b = model.NewBoolVar(f"b_{s}")
            gm = model.NewBoolVar(f"gm_{s}")
            for v in fs:
                model.AddImplication(v, gm)
            model.Add(m >= nA - M * (1 - b))
            model.Add(m >= nB - M * b)
            model.Add(c >= m - M * (1 - gm))
            obj.append(prm.gewicht_kunst * c)
            # Mini-Gruppen (1..kunst_klein_max Personen einer Option) zusätzlich bestrafen
            if prm.strafe_kunst_klein and prm.kunst_klein_max >= 1:
                K = prm.kunst_klein_max
                for side_idx, n in enumerate((nA, nB)):
                    p = model.NewBoolVar(f"kp_{side_idx}_{s}")   # n >= 1
                    q = model.NewBoolVar(f"kq_{side_idx}_{s}")   # n > K
                    small = model.NewBoolVar(f"ks_{side_idx}_{s}")
                    model.Add(n <= M * p)
                    model.Add(n <= K + M * q)
                    model.Add(n >= (K + 1) * q)
                    model.Add(small >= p - q - (1 - gm))
                    obj.append(prm.strafe_kunst_klein * small)

    # Partner: Belohnung bei gleicher Gruppe
    if prm.belohnung_partner and edges:
        for (i, j) in edges:
            zs = []
            for s in range(S):
                z = model.NewBoolVar(f"z_{i}_{j}_{s}")
                model.AddImplication(z, x[i][s])
                model.AddImplication(z, x[j][s])
                zs.append(z)
            obj.append(-prm.belohnung_partner * sum(zs))

    model.Minimize(sum(obj))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = prm.zeitlimit_s
    solver.parameters.num_workers = prm.worker
    solver.parameters.random_seed = prm.seed
    if solver_holder is not None:
        solver_holder["solver"] = solver
    cb = _CB(on_progress)
    t0 = time.time()
    st = solver.Solve(model, cb)
    dt = time.time() - t0

    if st == cp_model.INFEASIBLE:
        return {"status": "infeasible", "message": _explain_infeasible(people, prm, slots)}
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {"status": "unknown",
                "message": "Innerhalb des Zeitlimits wurde keine Lösung gefunden "
                           "(oder die Berechnung wurde abgebrochen). Zeitlimit erhöhen oder Parameter lockern."}

    # Lösung auslesen
    groups = []
    for s, sl in enumerate(slots):
        if not solver.Value(active[s]):
            continue
        members = []
        for i in range(N):
            if solver.Value(x[i][s]):
                if len(sl["foci"]) == 1:
                    f = sl["foci"][0]
                else:
                    side = 0 if solver.Value(y[(i, s, 0)]) else 1
                    f = sl["foci"][side]
                members.append((i, f))
        groups.append({"foci": list(sl["foci"]), "k": sl["k"], "members": members})
    order = {f: n for n, f in enumerate(foci)}
    groups.sort(key=lambda g: (len(g["foci"]), [order[f] for f in g["foci"]], g["k"]))

    return {
        "status": "optimal" if st == cp_model.OPTIMAL else "feasible",
        "objective": solver.ObjectiveValue(),
        "bound": solver.BestObjectiveBound(),
        "zeit_s": round(dt, 1),
        "result": build_result(people, kunst_werte, edges, groups, prm),
    }


def _explain_infeasible(people, prm, slots) -> str:
    N = len(people)
    msgs = []
    lo = -(-N // prm.max_groesse)
    hi = N // prm.min_groesse
    if lo > hi:
        msgs.append(f"{N} Personen lassen sich nicht in Gruppen der Grösse {prm.min_groesse}–{prm.max_groesse} aufteilen.")
    need = len(prm.pflicht_schwerpunkte)
    if need * prm.min_groesse > N:
        msgs.append(f"{need} Pflicht-Schwerpunkte × min. {prm.min_groesse} Personen > {N} Personen "
                    "(sofern keine gemischten Gruppen helfen).")
    n_foc = len({f for sl in slots for f in sl["foci"]})
    msgs.append(f"Mögliche Gruppentypen: {len(slots)} Plätze für {n_foc} Schwerpunkte.")
    msgs.append("Tipp: Gruppengrössen-Spanne vergrössern, Pflicht-Schwerpunkte reduzieren, "
                "mehr erlaubte Paare oder mehr Gruppen pro Schwerpunkt zulassen.")
    return "Keine zulässige Einteilung möglich. " + " ".join(msgs)


# ---------------------------------------------------------------- Ergebnis

def build_result(people, kunst_werte, edges, groups, prm: Params) -> dict:
    gid_of: dict[int, int] = {}
    for n, g in enumerate(groups, 1):
        for i, _ in g["members"]:
            gid_of[i] = n
    idx_of = {p.email: p.idx for p in people}
    foc_count: dict[str, int] = {}
    for g in groups:
        for f in g["foci"]:
            foc_count[f] = foc_count.get(f, 0) + 1
    counters: dict[str, int] = {}
    out_groups = []
    for g in groups:
        key = "+".join(g["foci"])
        counters[key] = counters.get(key, 0) + 1
        gid = len(out_groups) + 1
        mem = []
        for i, f in sorted(g["members"], key=lambda t: (t[1], people[t[0]].email)):
            p = people[i]
            partners = [people[b if a == i else a].email for a, b in edges if i in (a, b)]
            mem.append({
                "email": p.email, "name": p.name,
                "zugeteilter_schwerpunkt": f,
                "erfuellte_prio": _rank(p, f),
                "kunst": p.kunst,
                "partner_in_gruppe": [m for m in partners if gid_of[idx_of[m]] == gid],
                "partner_gewuenscht": partners,
            })
        counts = {f: sum(1 for m in mem if m["zugeteilter_schwerpunkt"] == f) for f in g["foci"]}
        kc = {k: sum(1 for m in mem if m["kunst"] == k) for k in kunst_werte}
        out_groups.append({
            "id": gid,
            "name": f"{key} {counters[key]}",
            "schwerpunkte": g["foci"],
            "anzahl": len(mem),
            "anzahl_pro_schwerpunkt": counts,
            "kunst": kc,
            "kunst_relevant": any(foc_count[f] >= 2 for f in g["foci"]),
            "mitglieder": mem,
        })

    N = len(people)
    prio_counts = {1: 0, 2: 0, 3: 0, 0: 0}
    for g in out_groups:
        for m in g["mitglieder"]:
            prio_counts[m["erfuellte_prio"]] += 1
    partner_total = sum(1 for p in people if any(p.idx in e for e in edges))
    same = sum(1 for a, b in edges if gid_of[a] == gid_of[b])
    stats = {
        "personen": N,
        "gruppen": len(out_groups),
        "gemischte_gruppen": sum(1 for g in out_groups if len(g["schwerpunkte"]) == 2),
        "prio1": prio_counts[1], "prio2": prio_counts[2], "prio3": prio_counts[3],
        "keine_prio": prio_counts[0],
        "partnerwahlen_gueltig": len(edges),
        "partnerwahlen_erfuellt": same,
        "personen_mit_partner": partner_total,
        "kunst_kleine_gruppen": sum(1 for g in out_groups if g["kunst_relevant"] for v in g["kunst"].values()
                                    if 1 <= v <= prm.kunst_klein_max) if len(kunst_werte) == 2 else 0,
        "kunst_minderheit_gesamt": sum(min(g["kunst"].values()) for g in out_groups if g["kunst_relevant"]) if len(kunst_werte) == 2 else 0,
    }
    return {"statistik": stats, "kunst_optionen": kunst_werte, "gruppen": out_groups}


def to_yaml(result: dict, issues: list[dict], prm: Params) -> str:
    doc = {
        "parameter": asdict(prm),
        "statistik": result["statistik"],
        "gruppen": [
            {
                "id": g["id"], "name": g["name"], "schwerpunkte": g["schwerpunkte"],
                "anzahl": g["anzahl"],
                "anzahl_pro_schwerpunkt": g["anzahl_pro_schwerpunkt"],
                "kunst": g["kunst"],
                "kunst_relevant": g["kunst_relevant"],
                "mitglieder": [
                    {k: m[k] for k in ("email", "name", "zugeteilter_schwerpunkt",
                                       "erfuellte_prio", "kunst", "partner_in_gruppe")}
                    for m in g["mitglieder"]
                ],
            } for g in result["gruppen"]
        ],
        "hinweise": [{"email": i["email"], "typ": i["code"], "text": i["text"]} for i in issues],
    }
    return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=100)
