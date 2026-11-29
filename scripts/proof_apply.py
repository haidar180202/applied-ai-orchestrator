"""Satu tujuan: buktikan satu lamaran benar-benar submitted.
Coba job sehat berurutan, berhenti saat status == 'submitted'.
Semua keluaran ditulis ke data/proof_apply.log (bukan stdout, biar selamat dari interupsi).
"""
import asyncio
import sys
from pathlib import Path

from aihawk.session import Session

WS = Path.home() / ".aihawk"
LOG = WS / "data" / "proof_apply.log"

# Urutan: ATS yang dikenal stabil, skor tinggi, Hindari careers-page.com (upload rusak).
TARGETS = [
    "https://social-discovery-ventures.breezy.hr/",   # diisi persis dari DB di bawah
]


def w(msg: str) -> None:
    with LOG.open("a", encoding="utf-8") as f:
        f.write(msg + "\n")
        f.flush()


async def main() -> None:
    s = Session(WS)
    w(f"\n=== RUN {Path(__file__).stat().st_mtime} ===")
    w(f"CV upload: {s._own_cv()}")
    w(f"Teks CV : {s.config.cv}")

    # Ambil dari store: ATS sehat, belum tersentuh, skor tertinggi.
    prefer = ("breezy", "teamtailor", "myworkdayjobs", "zohorecruit", "lenovo", "applytojob", "workable", "greenhouse", "lever")
    rows = [
        b for b in s.store.all()
        if getattr(b.job, "company", "").strip()
        and b.status not in ("submitted", "failed", "blocked", "refused", "unconfirmed")
        and any(p in getattr(b.job, "url", "").lower() for p in prefer)
    ]
    # Urutkan: prefer ATS dulu (paling stabil), baru skor.
    def rank(b):
        url = getattr(b.job, "url", "").lower()
        tier = next((i for i, p in enumerate(prefer) if p in url), len(prefer))
        return (tier, -(getattr(b, "score", 0) or 0))
    rows.sort(key=rank)
    w(f"Kandidat ATS sehat: {len(rows)}")
    for b in rows[:10]:
        w(f"  {round(getattr(b,'score',0) or 0,1)} | {getattr(b.job,'company','')[:34]:34} | {getattr(b.job,'title','')[:48]} | {getattr(b.job,'url','')}")

    for item in rows[:6]:
        j = item.job
        w("")
        w(f"--- APPLY: {getattr(j,'company','')} | {getattr(j,'title','')} | score {round(getattr(item,'score',0) or 0,1)}")
        w(f"    URL: {getattr(j,'url','')}")

        def log(m, _w=w):
            _w("  [log] " + m)

        def note(m, _w=w):
            if m:
                _w("     ... " + m)

        box = {}

        def done(it, out, box=box, _w=w):
            box["status"] = out.status
            box["reason"] = getattr(out, "reason", "")
            p = getattr(out, "proof", None)
            _w("  << STATUS: " + out.status)
            _w("     reason : " + str(getattr(out, "reason", "")))
            if p:
                _w("     verdict : " + str(getattr(p, "verdict", "")))
                _w("     evidence: " + " ".join(str(getattr(p, "evidence", "")).split())[:400])
                _w("     url     : " + str(getattr(p, "url", "")))
                _w("     shot    : " + str(getattr(p, "shot", "")))

        try:
            await s.send([item], log, lambda n, t, i: w(f"  >> {n}/{t}"), done, note)
        except Exception as e:
            w(f"  !! ERROR: {type(e).__name__}: {str(e)[:300]}")
            continue

        if box.get("status") == "submitted":
            w("")
            w("=== SUKSES: status submitted ===")
            break
        w(f"  -> lanjut job berikutnya (status {box.get('status')})")

    s.close()
    w("=== RUN SELESAI ===")


if __name__ == "__main__":
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("", encoding="utf-8")
    asyncio.run(main())
