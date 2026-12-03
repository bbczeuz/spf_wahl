"""Erzeugt eine zufällige Beispiel-Eingabedatei: python make_sample.py [N] [seed] > sample_data.yaml"""
import random, sys, yaml

N = int(sys.argv[1]) if len(sys.argv) > 1 else 150
rnd = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 7)
FOCI = ["PM", "BC", "WR", "BG", "MU", "SP", "FR", "IT", "EN", "EL", "LA", "bPM", "bBC", "bWR"]
W = [14, 12, 12, 8, 7, 12, 5, 7, 3, 2, 1, 3, 2, 2]
KUNST = ["Musik", "Bildnerisches Gestalten"]
people = []
for i in range(N):
    pr = []
    while len(pr) < 3:
        f = rnd.choices(FOCI, W)[0]
        if f not in pr:
            pr.append(f)
    people.append({"email": f"person{i+1:03d}@example.org", "name": f"Person {i+1:03d}",
                   "prio1": pr[0], "prio2": pr[1], "prio3": pr[2],
                   "gleichwertig": rnd.random() < 0.2, "kunst": rnd.choice(KUNST)})
for p in rnd.sample(people, N // 3):
    q = rnd.choice(people)
    if q is p: continue
    p["partner1"] = q["email"]
    if rnd.random() < 0.8: q.setdefault("partner1", p["email"])      # meist gegenseitig
for p in rnd.sample(people, N // 15):
    q = rnd.choice(people)
    if q is not p: p["partner2"] = q["email"]
yaml.safe_dump(people, sys.stdout, allow_unicode=True, sort_keys=False)
