"""Streamlit web UI. Run with: streamlit run app.py"""

from dotenv import load_dotenv

load_dotenv()

import streamlit as st  # noqa: E402

import charts  # noqa: E402
import history  # noqa: E402
import tools  # noqa: E402
from agent import Agent  # noqa: E402
from db import init_db  # noqa: E402

st.set_page_config(page_title="Personal Assistant", page_icon="📅", layout="wide")
init_db()

if "agent" not in st.session_state:
    st.session_state.agent = Agent()
    # (role, text) pairs for display, restored from the saved conversation
    st.session_state.chat = history.to_chat(st.session_state.agent.messages)

# ---------- sidebar: today at a glance ----------
with st.sidebar:
    st.header("Today")

    n = tools.get_daily_nutrition()
    for key, label, unit in [("calories", "Calories", "kcal"), ("protein_g", "Protein", "g")]:
        total, target = n["totals"][key], n["targets"][key]
        if target:
            st.metric(label, f"{total:g} / {target:g} {unit}")
            st.progress(min(total / target, 1.0))
        else:
            st.metric(label, f"{total:g} {unit}")
    if not n["targets"]["calories"]:
        st.caption("Tip: tell the assistant your daily targets.")

    if n["meals"]:
        with st.expander("Meals logged"):
            for m in n["meals"]:
                st.write(f"{m['description']}: {m['calories']} kcal, {m['protein_g']:g} g")

    st.subheader("Classes")
    classes = tools.get_schedule("today")["classes"]
    if classes:
        for c in classes:
            loc = f" · {c['location']}" if c["location"] else ""
            kind = f" ({c['type']})" if c.get("type") else ""
            st.write(f"**{c['start_time']}–{c['end_time']}** {c['module']}{kind}{loc}")
    else:
        st.caption("No classes today.")
    free = tools.find_free_time("today")["days"][0]["free"]
    if free:
        st.caption("Free: " + ", ".join(f"{f['start']}–{f['end']}" for f in free))

    if st.button("Sync timetable"):
        with st.spinner("Downloading timetable…"):
            try:
                r = tools.sync_timetable()
                st.toast(f"Synced {r['upcoming']} upcoming events")
            except Exception as e:
                st.error(str(e))
    if last := tools.timetable_synced_at():
        st.caption(f"Timetable last synced {last}")

    if st.button("Clear chat", help="Permanently deletes the saved conversation. Meals and classes are kept."):
        st.session_state.agent.reset()
        st.session_state.chat = []
        st.rerun()

# ---------- main area: chat + nutrition tabs ----------
st.title("Personal Assistant")
chat_tab, nutrition_tab = st.tabs(["Chat", "Nutrition"])

with chat_tab:
    for role, text in st.session_state.chat:
        with st.chat_message(role):
            st.markdown(text)

    if prompt := st.chat_input("Log a meal, add a class, or ask about your day…"):
        st.session_state.chat.append(("user", prompt))
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.spinner("Thinking…"):
                try:
                    reply = st.session_state.agent.chat(prompt)
                except Exception as e:
                    reply = f"Error: {e}"
            st.markdown(reply)
        st.session_state.chat.append(("assistant", reply))
        st.rerun()  # refresh the sidebar and charts with any new data

with nutrition_tab:
    period = st.segmented_control("Period", ["Last 7 days", "Last 30 days"], default="Last 7 days")
    h = tools.get_nutrition_history(30 if period == "Last 30 days" else 7)
    s, targets = h["summary"], h["targets"]

    if not s["days_logged"]:
        st.info("No meals logged in this period yet. Tell the assistant what you ate to fill this in.")
    else:
        c1, c2, c3 = st.columns(3)
        c1.metric("Avg calories", f"{s['avg_calories']:,.0f} kcal")
        c2.metric("Avg protein", f"{s['avg_protein_g']:,.0f} g")
        if s["days_protein_target_met"] is not None:
            c3.metric("Protein target met", f"{s['days_protein_target_met']} / {s['days_logged']} days")
        else:
            c3.metric("Days logged", f"{s['days_logged']} / {s['days']}")
        st.caption(
            f"Averages cover the {s['days_logged']} logged day(s) out of {s['days']}; "
            "gaps are days with nothing logged. Today's lighter bar is still in progress."
        )

        left, right = st.columns(2)
        left.altair_chart(
            charts.nutrition_chart(h["history"], "calories", "Calories", "kcal", targets["calories"]),
            width="stretch",
        )
        right.altair_chart(
            charts.nutrition_chart(h["history"], "protein_g", "Protein", "g", targets["protein_g"]),
            width="stretch",
        )
        if not (targets["calories"] and targets["protein_g"]):
            st.caption("Tip: tell the assistant your daily targets to see target lines.")

        with st.expander("Show as table"):
            st.dataframe(
                [
                    {"Date": f"{d['weekday'][:3]} {d['date']}",
                     "Calories (kcal)": d["calories"] if d["logged"] else None,
                     "Protein (g)": d["protein_g"] if d["logged"] else None}
                    for d in reversed(h["history"])
                ],
                hide_index=True,
                width="stretch",
            )
