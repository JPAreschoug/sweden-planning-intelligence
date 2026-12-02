import os
import pandas as pd
import streamlit as st
from scraper.collect import fetch_municipal_anslagstavlor, fetch_lantmateriet_detaljplaner

st.set_page_config(page_title="Swedish Planning Intelligence", layout="wide")

CSV_PATH = os.path.join("data", "bygglov_applications.csv")


@st.cache_data(ttl=300)
def load_data() -> pd.DataFrame:
    if not os.path.exists(CSV_PATH):
        return pd.DataFrame(columns=[
            "tgw_score", "submitted_date", "municipality", "reference",
            "address", "description", "floor_area_sqm", "applicant",
            "status", "matched_keywords", "application_url", "source"
        ])
    df = pd.read_csv(CSV_PATH)
    df["tgw_score"] = pd.to_numeric(df["tgw_score"], errors="coerce").fillna(0).astype(int)
    return df


with st.sidebar:
    st.subheader("Data & Refresh")
    st.caption("Daily collection runs automatically at 06:00 UTC via GitHub Actions and saves to `data/bygglov_applications.csv`.")
    if st.button("Reload latest CSV"):
        st.cache_data.clear()
        st.rerun()

    st.divider()
    with st.expander("Run ad-hoc collection (session only)"):
        if st.button("Fetch live notices now"):
            with st.spinner("Querying Lantmäteriet & municipal anslagstavlor..."):
                live_rows = fetch_lantmateriet_detaljplaner(limit=50) + fetch_municipal_anslagstavlor()
                if live_rows:
                    st.session_state["adhoc_df"] = pd.DataFrame(live_rows)
                    st.success(f"Fetched {len(live_rows)} matching leads for this session.")
                else:
                    st.info("No new matching leads returned.")

df = load_data()
if "adhoc_df" in st.session_state:
    df = pd.concat([st.session_state["adhoc_df"], df], ignore_index=True).drop_duplicates(
        subset=["municipality", "reference"]
    )

st.title("Application pipeline")

c1, c2, c3, c4 = st.columns([1.4, 1.3, 1.1, 1.1])
with c1:
    search = st.text_input("Search", placeholder="Lager, fastighet, kommun...")
with c2:
    min_score = st.slider("Minimum TGW score", min_value=0, max_value=100, value=35)
with c3:
    statuses = sorted(df["status"].dropna().unique().tolist())
    sel_status = st.multiselect("Status", statuses, placeholder="No options to select")
with c4:
    munis = sorted(df["municipality"].dropna().unique().tolist())
    sel_muni = st.multiselect("Municipality (Kommun)", munis, placeholder="Choose options")

filtered = df[df["tgw_score"] >= min_score].copy()
if search:
    q = search.lower()
    mask = (
        filtered["description"].fillna("").str.lower().str.contains(q)
        | filtered["address"].fillna("").str.lower().str.contains(q)
        | filtered["municipality"].fillna("").str.lower().str.contains(q)
        | filtered["applicant"].fillna("").str.lower().str.contains(q)
        | filtered["reference"].fillna("").str.lower().str.contains(q)
    )
    filtered = filtered[mask]
if sel_status:
    filtered = filtered[filtered["status"].isin(sel_status)]
if sel_muni:
    filtered = filtered[filtered["municipality"].isin(sel_muni)]

st.caption(f"Showing {len(filtered)} of {len(df)} stored applications. Scores are indicative screening signals, not qualified sales opportunities.")

st.dataframe(
    filtered[[
        "tgw_score", "submitted_date", "municipality", "reference",
        "address", "description", "floor_area_sqm", "applicant", "status", "application_url"
    ]],
    use_container_width=True,
    hide_index=True,
    column_config={
        "tgw_score": st.column_config.ProgressColumn("TGW score", min_value=0, max_value=100, format="%d"),
        "floor_area_sqm": st.column_config.NumberColumn("Floor area (m²)", format="%d"),
        "application_url": st.column_config.LinkColumn("Application link", display_text="Open application"),
    },
)

st.download_button(
    "Download filtered applications (CSV)",
    data=filtered.to_csv(index=False).encode("utf-8"),
    file_name="swedish_planning_filtered.csv",
    mime="text/csv",
)

st.header("Lead detail")
if not filtered.empty:
    options = [
        f"{r['reference']} | {r['address']}, {r['municipality']} | score {r['tgw_score']}"
        for _, r in filtered.iterrows()
    ]
    selected_label = st.selectbox("Select an application", options)
    idx = options.index(selected_label)
    lead = filtered.iloc[idx]

    left, right = st.columns([2.2, 1])
    with left:
        st.markdown(f"**{lead['description']}**")
        st.write(f"Municipality: {lead['municipality']}")
        st.write(f"Applicant: {lead['applicant']}")
        st.write(f"Submitted: {lead['submitted_date']}")
        st.write(f"Status: {lead['status']}")
        st.write(f"Matched keywords: {lead['matched_keywords']}")
    with right:
        st.caption("TGW opportunity score")
        st.markdown(f"## {lead['tgw_score']}")
        sqm_display = f"{int(lead['floor_area_sqm']):,} m²" if pd.notna(lead["floor_area_sqm"]) and str(lead["floor_area_sqm"]).strip() else "None"
        st.write(f"Floor area: {sqm_display}")
        st.link_button("Open original application", str(lead["application_url"]))
        st.write(f"Source: {lead['source']}")

st.caption("Swedish Planning Intelligence · v0.2 (Free Stack) · Verify every lead against the original municipal diarium.")
