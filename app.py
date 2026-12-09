# -*- coding: utf-8 -*-
"""Team portal — read-only view of an encrypted snapshot. Title and labels come from secrets / the snapshot."""
import json, os
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="Team Portal", layout="wide")


def _secret(k):
    try:
        return st.secrets.get(k)
    except Exception:
        return None


def _gate():
    """비밀번호 잠금(공개 배포용). 비밀번호 설정이 없으면 아무것도 보여주지 않는다(fail-closed).
    로그인하면 주소에 ?t=토큰 이 붙음 → 그 주소를 북마크하면 다음부터 바로 열림. 비밀번호를 바꾸면 토큰도 무효."""
    import hashlib, hmac
    pw = _secret("app_password")
    if os.environ.get("ROS_LOCAL") == "1" and not pw:
        return
    if not pw:
        st.error("Locked.")
        st.stop()
    tok = hmac.new(str(pw).encode(), b"ros-remember-v1", hashlib.sha256).hexdigest()[:32]
    if st.session_state.get("ok") or hmac.compare_digest(st.query_params.get("t", ""), tok):
        st.session_state["ok"] = True
        if st.query_params.get("t") != tok:
            st.query_params["t"] = tok
        return
    st.title("Team Portal")
    v = st.text_input("비밀번호", type="password")
    if v and hmac.compare_digest(v, str(pw)):
        st.session_state["ok"] = True
        st.query_params["t"] = tok
        st.rerun()
    elif v:
        st.error("비밀번호가 다릅니다")
    st.stop()


_gate()

STG = [("universe", "유니버스"), ("ri", "Raw Idea"), ("cp", "Combat Pak"), ("hedge", "헤지 종목발굴"),
       ("fs", "Full Spread·Initial Modeling"), ("var", "VAR"), ("val", "상세모델·Valuation"),
       ("final", "Final In-depth"), ("size", "Sizing·Risk"), ("mon", "Monitor")]
STG_I = {k: i for i, (k, _) in enumerate(STG)}
CASE2STG = {"S01": "ri", "S02": "cp", "S03": "fs", "S04": "var", "S05": "val", "S06": "final",
            "S07": "hedge", "S08": "final", "S09": "size", "S10": "mon"}
VERD = {"FULL_DD": ("진행", "PROCEED"), "WATCH": ("관찰", "WATCH"), "PASS": ("제외", "PASS"), "SHORT": ("숏 리서치", "SHORT")}
SRC_G = {}


@st.cache_data(ttl=600)
def load():
    d = Path(__file__).parent / "data"
    p = os.environ.get("ROS_SNAPSHOT")
    if p or (d / "snapshot.json").exists():
        return json.loads(Path(p or d / "snapshot.json").read_text(encoding="utf-8"))
    from cryptography.fernet import Fernet  # 공개 레포에는 암호화본만 있음, 키는 Streamlit Secrets
    return json.loads(Fernet(str(_secret("snapshot_key")).encode()).decrypt((d / "snapshot.enc").read_bytes()).decode("utf-8"))


def stg_of(r):
    i = STG_I["cp"] if r.get("combat_pak") else STG_I["ri"]
    c = CASE2STG.get(r.get("stage"))
    return max(i, STG_I[c]) if c else i


def verd(r):
    return VERD.get(r.get("g0_bucket"), ("미정", ""))[0]


def pct(x):
    return "–" if x is None else f"{x * 100:.1f}%" if abs(x) < 5 else f"{x:.1f}%"


def won(x):
    return "–" if x is None else f"{x:,.0f}원"


def slack_url(r):
    if not r.get("slack_ts"):
        return None
    return f"https://slack.com/archives/{r.get('slack_channel') or _secret('slack_channel') or ''}/p{str(r['slack_ts']).replace('.', '')}"


def key_alerts(mon):
    out = []
    for t in mon.get("triggers") or []:
        if t.get("status") == "HIT":
            what = f"주가 {won(t.get('price'))} (기준 {won(t.get('threshold'))})" if t.get("kind") == "PRICE" else (t.get("rationale") or "")
            out.append((2, "🔴 도달", f"**{t.get('name')}** 트리거 도달 — {what} → {t.get('to_opinion')} 검토"))
        elif t.get("status") == "ARMED" and t.get("kind") == "PRICE" and t.get("gap_pct") is not None and abs(t["gap_pct"]) <= 5:
            out.append((1, "🟠 근접", f"**{t.get('name')}** 트리거 가격 근접 — 현재 {won(t.get('price'))}, 기준 {won(t.get('threshold'))} ({t['gap_pct']:+}%)"))
    for c in mon.get("c7") or []:
        if "DAY" in (c.get("date_text") or "") or "추정" in (c.get("date_text") or ""):
            out.append((0, "🟡 7일 내", f"**{c.get('name')}** {c.get('date_text')} · {c.get('title')}"))
    return sorted(out, key=lambda a: -a[0])


def alert_box(al, n):
    with st.container(border=True):
        st.markdown("**Key alert** <span style='color:gray;font-size:0.85em'>트리거 도달·가격 근접(±5%)·7일 내 이벤트</span>", unsafe_allow_html=True)
        if not al:
            st.caption("없음")
        for _, tag, txt in al[:n]:
            st.markdown(f"{tag} {txt}")
        if len(al) > n:
            st.caption(f"전체 {len(al)}건 → Monitor 탭")


S = load()


NAV_FIX = """<script>
// srcdoc iframe 안에서는 #해시 이동이 안 먹으므로 탭 이동을 직접 처리
go = function (tab, filters) { STATE.tab = tab; STATE.filters = filters || {}; route(); };
document.addEventListener("click", e => {
  const a = e.target.closest("a[href^='#']"); if (!a) return;
  e.preventDefault(); const t = a.getAttribute("href").slice(1).split("?")[0]; if (t) go(t);
}, true);
</script>"""


def _bundle_html(b):
    """원래 대시보드(HTML/CSS/JS)를 그대로 띄우고, /api/* 요청은 암호 해제된 스냅샷에서 응답(읽기 전용)."""
    j = lambda o: json.dumps(o, ensure_ascii=False).replace("</", "<" + chr(92) + "/")  # noqa: E731
    shim = """<script>
const __API = %s;
window.__RO = true;  // read-only
const __ORIG_FETCH = window.fetch;
window.fetch = async (u, o) => {
  const path = String(u).split("?")[0].replace(location.origin, "");
  if (o && o.method && o.method !== "GET") return new Response(JSON.stringify({error: "읽기 전용 화면입니다"}), {status: 403});
  if (path in __API) return new Response(JSON.stringify(__API[path]), {status: 200, headers: {"Content-Type": "application/json"}});
  return new Response(JSON.stringify({error: "공유 화면에서는 제공되지 않습니다"}), {status: 404});
};
document.addEventListener("click", e => { const a = e.target.closest("a[href^='/api/funnel/doc']"); if (a) { e.preventDefault(); alert("원문 파일은 공유 화면에서 열 수 없습니다"); } }, true);
</script>""" % j(b["api"])
    h = b["index"]
    import re
    h = re.sub(r'<link rel="stylesheet"[^>]*>', lambda _: "<style>" + b["css"] + "</style>", h)
    h = re.sub(r'<script src="[^"]*"></script>\s*', "", h)
    h = h.replace("</body>", shim + "".join("<script>" + x.replace("</script", "<" + chr(92) + "/script") + "</script>" for x in b["js"]) + NAV_FIX + "</body>")
    return h


if S.get("bundle"):
    st.markdown("<style>.block-container{padding:0.5rem 0.5rem 0 0.5rem;max-width:100%}header[data-testid=stHeader]{display:none}</style>",
                unsafe_allow_html=True)
    import streamlit.components.v1 as components
    components.html(_bundle_html(S["bundle"]), height=2200, scrolling=True)
    st.caption(f"읽기 전용 · 기준 {S['exported_at'][:16].replace('T', ' ')} KST · 대외비")
    st.stop()
rows = [dict(r, si=stg_of(r), v=verd(r)) for r in S["rows"]]
U = S.get("universe")

SRC_G.update(S.get("src_labels") or {})
st.title(_secret("app_title") or S.get("title") or "Team Portal")
st.caption(f"읽기 전용 스냅샷 · 기준 {S['exported_at'][:16].replace('T', ' ')} KST · 대외비")
t1, t2, t3, t4 = st.tabs(["Overview", "Research Pipeline", "Raw Idea", "Monitor"])

# ------------------------------------------------------------------ Overview
with t1:
    alert_box(key_alerts(S["monitoring"]), 6)
    reach = [0] * len(STG)
    now = [0] * len(STG)
    mix = [dict() for _ in STG]
    for r in rows:
        now[r["si"]] += 1
        for i in range(1, r["si"] + 1):
            reach[i] += 1
            mix[i][r["v"]] = mix[i].get(r["v"], 0) + 1
    reach[0] = now[0] = U
    cols = st.columns(5)
    for i, (k, lab) in enumerate(STG):
        with cols[i % 5].container(border=True):
            st.caption(f"{i}. {lab}" + (" (롱숏 별도)" if k == "hedge" else ""))
            st.markdown(f"### {reach[i] or 0:,}")
            st.caption("시총 1,000억 이상" if i == 0 else " · ".join(f"{a} {b}" for a, b in mix[i].items()) or "–")
            if i:
                st.caption(f"현재 단계 {now[i]}")
    st.caption(f"단계별 누적 도달 종목 수 · Raw Idea {len(rows)}종목 · Combat Pak {sum(1 for r in rows if r.get('combat_pak'))}")

# ------------------------------------------------------------------ Research Pipeline + 종목 페이지
with t2:
    c1, c2, c3 = st.columns([2, 2, 2])
    q = c1.text_input("종목명·코드", "")
    sf = c2.selectbox("단계", ["전체"] + [l for _, l in STG[1:]])
    vf = c3.selectbox("판정", ["전체", "진행", "관찰", "제외", "숏 리서치", "미정"])
    sel = [r for r in rows
           if (sf == "전체" or STG[r["si"]][1] == sf) and (vf == "전체" or r["v"] == vf)
           and (not q or q.lower() in (r.get("name") or "").lower() or q in (r.get("ticker") or ""))]
    sel.sort(key=lambda r: (-r["si"], -(r.get("pw") if r.get("pw") is not None else -99)))
    df = pd.DataFrame([{"종목": r["name"], "코드": r["ticker"], "판정": r["v"], "기대수익": pct(r.get("pw")),
                        **{l: ("●" if i == r["si"] else "✓" if i < r["si"] else "") for i, (_, l) in enumerate(STG) if i},
                        "현재 단계": STG[r["si"]][1]} for r in sel])
    st.caption(f"{len(sel)}종목 · 행을 고르면 아래에 종목 페이지")
    ev = st.dataframe(df, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", height=420)
    pick_i = (ev.selection.rows or [None])[0] if ev else None
    names = [f"{r['name']} ({r['ticker']})" for r in sel]
    choice = st.selectbox("종목 페이지", names, index=pick_i if pick_i is not None else None, placeholder="종목 선택")
    if choice:
        r = sel[names.index(choice)]
        d = (S["cases"].get(r.get("case_id") or "") or {})
        c, a = d.get("case") or {}, d.get("assessment") or {}
        st.subheader(f"{r['name']} {r['ticker']} · {r['v']}")
        st.markdown(" › ".join(f"**{l}**" if i == r["si"] else (l if i < r["si"] else f"<span style='color:#bbb'>{l}</span>")
                               for i, (_, l) in enumerate(STG) if i), unsafe_allow_html=True)
        L, R = st.columns(2)
        with L.container(border=True):
            st.markdown("**Thesis**")
            st.write(c.get("thesis") or "–")
            irr = f" · 연환산 {pct(a.get('expected_irr'))}" if a.get("expected_irr") is not None else ""
            st.markdown(f"- 현재 단계: **{STG[r['si']][1]}**\n- 기대수익(확률가중): {pct(r.get('pw'))}{irr}\n"
                        f"- 기준 주가: {won(c.get('price'))} {c.get('price_asof') or ''}\n- 다음 할 일: {c.get('next_action') or '–'}")
            docs = [f"Raw Idea 문서 {r.get('doc_date') or ''} v{r.get('version') or ''}" if r.get("doc_name") else "Raw Idea 문서 없음",
                    "Combat Pak 있음" if r.get("combat_pak") else "Combat Pak 없음"]
            su = slack_url(r)
            st.markdown(" · ".join(docs) + (f" · [Slack 스레드]({su})" if su else ""))
            if a.get("decision_reason"):
                with st.expander("판정 근거"):
                    st.write(a["decision_reason"])
        with R.container(border=True):
            st.markdown("**시나리오**")
            sc = a.get("scenario") or []
            if sc:
                st.dataframe(pd.DataFrame([{"시나리오": s.get("name"), "확률": f"{round(100 * (s.get('prob') or 0))}%",
                                            "목표가": won(s.get("tp")), "수익": pct(s.get("ret_vs_price_pct")),
                                            "근거": s.get("driver")} for s in sc]), hide_index=True, width="stretch")
            else:
                st.caption("없음")
            if a.get("kill_factors"):
                st.markdown("**Kill factor**\n" + "\n".join(f"- {k}" for k in a["kill_factors"]))
        L2, R2 = st.columns(2)
        with L2.container(border=True):
            st.markdown("**VAR 포인트**")
            vl = d.get("var_lanes") or {}
            st.markdown("\n".join(f"- **{k}** {' / '.join(v)}" for k, v in vl.items()) if vl else "아직 없음 — VAR 단계에서 채움")
            st.markdown("**헤지 후보**")
            st.caption("아직 없음 — 헤지 종목발굴 단계에서 채움")
        with R2.container(border=True):
            st.markdown("**카탈리스트**")
            ct = d.get("catalysts") or []
            if ct:
                st.dataframe(pd.DataFrame([{"일자": x.get("date_text") or x.get("event_date"), "강도": x.get("strength"),
                                            "내용": x.get("title")} for x in ct]), hide_index=True, width="stretch", height=260)
            else:
                st.caption("없음")
        if d.get("triggers"):
            with st.container(border=True):
                st.markdown("**재평가 트리거**")
                st.dataframe(pd.DataFrame(d["triggers"]), hide_index=True, width="stretch")
        if not r.get("case_id"):
            st.info("Research OS 케이스 미등록 — Slack 기록만 있음")

# ------------------------------------------------------------------ Raw Idea
with t3:
    vc = pd.Series([r["v"] for r in rows]).value_counts()
    k = st.columns(7)
    k[0].metric("Raw Idea 종목", len(rows))
    k[1].metric("Combat Pak", sum(1 for r in rows if r.get("combat_pak")))
    for j, x in enumerate(["진행", "관찰", "제외", "숏 리서치", "미정"]):
        k[j + 2].metric(x, int(vc.get(x, 0)))
    L, R = st.columns(2)
    with L.container(border=True):
        st.markdown("**출처별**")
        g = {}
        for s in S.get("by_source") or []:
            t = g.setdefault(s.get("group") or "UNK", dict(후보=0, RI=0, CP=0, 진행=0, 관찰=0, 제외=0))
            for kk, src in [("후보", "candidates"), ("RI", "raw_idea"), ("CP", "cp"), ("진행", "full_dd"), ("관찰", "watch"), ("제외", "passed")]:
                t[kk] += s.get(src) or 0
        st.dataframe(pd.DataFrame([{"출처": SRC_G.get(kk, kk), **v} for kk, v in sorted(g.items(), key=lambda x: -x[1]["RI"])])
                     .rename(columns={"RI": "Raw Idea", "CP": "Combat Pak"}), hide_index=True, width="stretch")
        st.caption("한 종목이 여러 출처에 걸치면 각 출처에 모두 셈")
    with R.container(border=True):
        lr, gp = S.get("last_run") or {}, S.get("gaps") or {}
        month = S["exported_at"][:7]
        st.markdown(f"**월간 체크리스트** {month}")
        ck = lambda ok, txt: st.markdown(f"{'☑' if ok else '☐'} {txt}")  # noqa: E731
        ck(str(lr.get("scheduled_for") or "")[:7] == month, f"월간 유니버스 스크리닝 실행 (최근 {lr.get('scheduled_for') or '없음'}, 유니버스 {U:,})")
        ck(not gp.get("slack_no_case"), f"Slack에 올렸는데 Research OS 미등록 **{gp.get('slack_no_case', 0)}**")
        ck(not gp.get("no_qa"), f"독립 QA 없는 Raw Idea **{gp.get('no_qa', 0)}**")
        ck(not gp.get("unknown"), f"출처 미상 정리 **{gp.get('unknown', 0)}**")
        ck(not gp.get("no_slack"), f"Raw Idea 작성했는데 Slack 미게시 **{gp.get('no_slack', 0)}**")
        ck(False, f"관찰(WATCH) 종목 트리거 재점검 **{int(vc.get('관찰', 0))}**")
    st.markdown("#### Daily 후보 → Raw Idea 판정 (Inbox)")
    ib = pd.DataFrame(S.get("inbox") or [])
    if len(ib):
        stt = st.selectbox("상태", ["전체"] + sorted(ib["intake_status"].dropna().unique().tolist()))
        if stt != "전체":
            ib = ib[ib["intake_status"] == stt]
        st.dataframe(ib.rename(columns={"received_at": "수신", "source_type": "출처유형", "source_name": "출처", "sec_name": "종목",
                                        "ticker_raw": "입력코드", "short_thesis": "요지", "why_now": "Why now", "catalyst": "카탈리스트",
                                        "strategy": "전략", "direction": "방향", "intake_status": "상태"}),
                     hide_index=True, width="stretch", height=400)
    else:
        st.caption("없음")

# ------------------------------------------------------------------ Monitor
with t4:
    mon = S["monitoring"]
    alert_box(key_alerts(mon), 50)
    st.markdown(f"**트리거 보드** (as-of {mon.get('asof')})")
    tr = pd.DataFrame(mon.get("triggers") or [])
    if len(tr):
        st.dataframe(tr.drop(columns=["case_id"], errors="ignore"), hide_index=True, width="stretch", height=300)
    cols = st.columns(3)
    for col, key, lab in zip(cols, ["c7", "c30", "c90"], ["7일", "30일", "90일"]):
        with col.container(border=True):
            lst = mon.get(key) or []
            st.markdown(f"**{lab} ({len(lst)})**")
            if lst:
                st.dataframe(pd.DataFrame(lst)[["date_text", "name", "title", "case_status"]], hide_index=True, width="stretch", height=280)
    with st.container(border=True):
        w = mon.get("watch") or []
        st.markdown(f"**WATCH ({len(w)}) — 재평가 트리거 감시**")
        if w:
            st.dataframe(pd.DataFrame([{"종목": x["name"], "IRR": pct(x.get("expected_irr")), "가격": won(x.get("price")),
                                        "기준일": x.get("asof_price")} for x in w]), hide_index=True, width="stretch")
