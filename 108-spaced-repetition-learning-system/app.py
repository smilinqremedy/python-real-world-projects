"""
Streamlit Frontend for Intelligent Spaced-Repetition Learning System.
"""
import pandas as pd
import streamlit as st

from storage import SpacedRepetitionService

st.set_page_config(page_title="Spaced-Repetition Learning", page_icon="🧠", layout="wide")
st.title("🧠 Intelligent Spaced-Repetition Learning System")

svc = SpacedRepetitionService()
algo = st.sidebar.selectbox("Scheduling Algorithm", ["sm2", "simple"])

tabs = st.tabs(["📝 Review Due Cards", "📚 Topics & Flashcards", "📅 Upcoming & Stats"])

with tabs[0]:
    due = svc.get_due_cards()
    st.subheader(f"Due Today ({len(due)} card(s))")
    if not due:
        st.success("All caught up! No cards due right now.")
    else:
        card = due[0]
        st.markdown(f"**Topic:** `{card['topic_name']}` | **Ease:** `{card['ease_factor']}` | **Interval:** `{card['interval_days']}d`")
        st.info(f"**Question:** {card['question']}")
        if st.checkbox("Reveal Answer", key=f"reveal_{card['id']}"):
            st.success(f"**Answer:** {card['answer']}")
            quality = st.slider("Recall Quality (0 = Forgot, 5 = Effortless)", 0, 5, 4, key=f"q_{card['id']}")
            if st.button("Submit Review", key=f"sub_{card['id']}"):
                upd = svc.record_review(card["id"], quality=quality, algorithm=algo)
                st.toast(f"Scheduled next review for {upd['next_review_date']} ({upd['interval_days']}d)")
                st.rerun()

with tabs[1]:
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Create Learning Topic")
        t_name = st.text_input("Topic Name")
        t_desc = st.text_input("Description")
        if st.button("Create Topic") and t_name:
            try:
                svc.create_topic(t_name, t_desc)
                st.success(f"Topic '{t_name}' created.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    with col2:
        st.subheader("Add Flashcard")
        topics = svc.list_topics()
        if topics:
            t_map = {t["name"]: t["id"] for t in topics}
            sel = st.selectbox("Topic", list(t_map.keys()))
            q_in = st.text_input("Question")
            a_in = st.text_area("Answer")
            if st.button("Add Flashcard") and q_in and a_in:
                svc.add_flashcard(t_map[sel], q_in, a_in)
                st.success("Flashcard added.")
                st.rerun()

with tabs[2]:
    stats = svc.get_learning_statistics()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Topics", stats["total_topics"])
    c2.metric("Total Cards", stats["total_cards"])
    c3.metric("Due Now", stats["due_now"])
    c4.metric(
        "Recorded Accuracy",
        f"{stats['recorded_accuracy_pct']}%" if stats["recorded_accuracy_pct"] is not None else "No data yet",
    )
    st.caption(stats["data_status"])

    upcoming = svc.get_upcoming_schedule(within_days=14)
    if upcoming:
        st.subheader("Upcoming Revision Tasks (Next 14 Days)")
        st.dataframe(pd.DataFrame(upcoming), use_container_width=True)
