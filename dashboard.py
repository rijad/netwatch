"""Streamlit dashboard for netwatch (SQLite).

Run from this directory::

    pip install streamlit>=1.33 pandas matplotlib
    streamlit run dashboard.py

Live refresh: ``st.fragment(run_every=...)`` (Streamlit >= 1.33), interval iz ``POLL_INTERVAL``.
"""

from __future__ import annotations

import logging

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from config import POLL_INTERVAL, Settings, targets_from_config
from storage import Storage

logger = logging.getLogger("netwatch.dashboard")

_REFRESH_SEC = max(1.0, float(POLL_INTERVAL))


def _storage() -> Storage:
    return Storage(Settings.from_env().db_path)


def _render_live_panel() -> None:
    """Sadržaj koji se periodički ponovno učitava iz SQLite."""
    try:
        store = _storage()
    except Exception:
        logger.exception("opening storage failed")
        st.error("Could not open SQLite database.")
        return

    names = [t.name for t in targets_from_config() if t.enabled]

    st.header("Uptime")
    try:
        status = store.get_status_snapshot(names)
    except Exception:
        logger.exception("get_status_snapshot failed")
        st.error("Could not load status from the database.")
        status = []

    cols = st.columns(max(len(status), 1))
    for i, row in enumerate(status):
        with cols[i % len(cols)]:
            st.metric(label=str(row["target"]), value=str(row["state"]))
            ts = row.get("last_change")
            st.caption("Last sample: " + (str(ts) if ts else "—"))

    st.header("Outage timeline (recent)")
    try:
        events = store.get_recent_events_chronological(500)
    except Exception:
        logger.exception("get_recent_events_chronological failed")
        st.error("Could not load outage events.")
        events = []

    if not events:
        st.write("Još nema outage događaja u bazi (to je normalno dok sve radi).")
    else:
        ev_df = pd.DataFrame(events)
        if "duration_seconds" in ev_df.columns:
            ev_df["duration_seconds"] = ev_df["duration_seconds"].apply(
                lambda x: round(float(x), 2) if pd.notna(x) else None,
            )
        st.dataframe(ev_df, use_container_width=True, hide_index=True)

    st.header("Ping tijek (zadnji uzorci)")
    try:
        ping_rows = store.get_recent_ping_samples(6000)
    except Exception:
        logger.exception("get_recent_ping_samples failed")
        ping_rows = []
    if not ping_rows:
        st.caption("Nema redova u `ping_samples` — pokreni `main.py` barem jedan ciklus.")
    else:
        pdf = pd.DataFrame(ping_rows)
        pdf = pdf[pdf["target_name"].isin(names)]
        if pdf.empty:
            st.caption("U zadnjem izrezku nema podataka za trenutne ciljeve iz configa.")
        else:
            pdf["ts"] = pd.to_datetime(pdf["ts"], utc=True)
            wide = pdf.pivot_table(index="ts", columns="target_name", values="ok", aggfunc="last")
            wide = wide.reindex(columns=list(names)).sort_index()
            st.caption("1 = ping OK, 0 = neuspjeh (isti `ts` = isti krug mjerenja).")
            st.line_chart(wide)

    st.header("Downtime (completed outages)")
    try:
        totals = store.get_downtime_totals_by_target()
    except Exception:
        logger.exception("get_downtime_totals_by_target failed")
        st.error("Could not load downtime totals.")
        totals = []

    by_target = {r["target"]: r["total_seconds"] for r in totals}
    minutes = [by_target.get(n, 0.0) / 60.0 for n in names]
    chart_df = pd.DataFrame({"target": list(names), "minutes": minutes})
    chart_df["target"] = chart_df["target"].astype(str)
    chart_df["minutes"] = chart_df["minutes"].astype(float)

    st.caption("Ukupno minuta offline po cilju (zbroj OUTAGE_END duration_seconds / 60).")

    st.dataframe(chart_df.rename(columns={"target": "Cilj", "minutes": "Minute"}), hide_index=True)

    if chart_df.empty:
        st.info("Nema omogućenih ciljeva za graf.")
    else:
        fig, ax = plt.subplots(figsize=(10, 4))
        xpos = range(len(chart_df))
        ax.bar(xpos, chart_df["minutes"], color="#2E86AB", width=0.65)
        ax.set_xticks(list(xpos))
        ax.set_xticklabels(list(chart_df["target"]), rotation=25, ha="right")
        ax.set_ylabel("Minute offline")
        ax.set_xlabel("Cilj")
        mmax = float(chart_df["minutes"].max())
        top = max(0.5, mmax * 1.15) if mmax > 0 else 0.5
        ax.set_ylim(0, top)
        ax.grid(axis="y", linestyle="--", alpha=0.35)
        for i, v in enumerate(chart_df["minutes"]):
            ax.text(i, min(v + top * 0.02, top * 0.98), f"{v:.2f}", ha="center", va="bottom", fontsize=9)
        fig.tight_layout()
        st.pyplot(fig)
        plt.close(fig)


if hasattr(st, "fragment"):
    _live_panel = st.fragment(run_every=_REFRESH_SEC)(_render_live_panel)
else:
    _live_panel = None


def main() -> None:
    st.set_page_config(page_title="netwatch", layout="wide")
    st.title("netwatch")
    st.caption(
        f"Automatsko osvježavanje svakih ~{_REFRESH_SEC:.0f} s. "
        "Agent (`main.py`) mora raditi da pingovi upadaju u bazu.",
    )

    if _live_panel is None:
        st.warning(
            "Instaliraj Streamlit **>= 1.33** za live osvježavanje: `pip install -U streamlit`. "
            "Do tada: ručno osvježi stranicu (R ili gumb u pregledniku).",
        )
        _render_live_panel()
        return

    _live_panel()


main()
