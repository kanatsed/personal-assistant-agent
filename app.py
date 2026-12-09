"""Streamlit web UI. Run with: streamlit run app.py"""

from dotenv import load_dotenv

load_dotenv()

import streamlit as st  # noqa: E402

import tools  # noqa: E402
from agent import Agent  # noqa: E402
from db import init_db  # noqa: E402

st.set_page_config(page_title="Personal Assistant", page_icon="📅", layout="wide")
init_db()

if "agent" not in st.session_state:
    st.session_state.agent = Agent()
    st.session_state.chat = []  # (role, text) pairs for display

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

    if st.button("Sync timetable"):
        with st.spinner("Downloading timetable…"):
            try:
                r = tools.sync_timetable()
                st.toast(f"Synced {r['upcoming']} upcoming events")
            except Exception as e:
                st.error(str(e))
    if last := tools.timetable_synced_at():
        st.caption(f"Timetable last synced {last}")

    if st.button("Clear chat"):
        st.session_state.agent.reset()
        st.session_state.chat = []
        st.rerun()

# ---------- main chat ----------
st.title("Personal Assistant")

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
    st.rerun()  # refresh the sidebar with any new data
