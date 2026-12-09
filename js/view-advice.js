/*
 * 「アドバイス」画面と「コーチ」画面
 *
 * 文そのものは advice.js にあります。ここは並べ方だけ。
 */

/** 画面の中の切り替えボタン（3つ並び）。items: [[値, 表示], …]、attr: data-◯◯ の名前 */
function subTabs(items, attr, cur) {
  return (
    '<div style="display:grid;grid-template-columns:repeat(' +
    (items.length > 6 ? 4 : items.length > 5 ? 3 : items.length) + // v44：6つは3列×2段、v55：7つ以上は4列（スマホの幅に収める）
    ',minmax(0,1fr));gap:6px">' +
    items
      .map(
        (x) =>
          '<button class="' +
          (cur === x[0] ? "act" : "ghost") +
          '" style="white-space:nowrap;font-size:14px;padding:0 2px" data-' +
          attr +
          '="' +
          x[0] +
          '" aria-pressed="' +
          (cur === x[0]) +
          '">' +
          x[1] +
          "</button>",
      )
      .join("") +
    "</div>"
  );
}

/** 番手の名前と距離を左右に置いた、枠の見出し */
function clubHead(name, right) {
  return (
    '<div style="display:flex;justify-content:space-between;align-items:baseline;gap:8px"><div class="h" style="font-size:18px">' +
    esc(name) +
    '</div><div style="font-weight:700;color:var(--accent);white-space:nowrap">' +
    right +
    "</div></div>"
  );
}

/** 「アドバイス」画面を描く（番手別／残り距離／ラフ・傾斜） */
function adviceView() {
  const sec = U.adv || "club",
    n = R.cur,
    h = H(n);
  const tabs =
    '<section class="card">' +
    subTabs(
      [
        ["club", "番手別"],
        ["chart", "残り距離"],
        ["lie", "ラフ・傾斜"],
      ].concat(D.some((d) => d.goal) ? [["plan", "スコア計画"]] : []), // v49：計画のあるコースだけ
      "adv",
      sec,
    ) +
    '<p class="note">今は' +
    n +
    "番 Par" +
    D[n - 1].p +
    "・球の場所は" +
    LIE[lieOf(h)] +
    "です。下の「ホール」で戻れます。</p></section>";
  app.innerHTML =
    tabs +
    (sec === "club"
      ? adviceClubs()
      : sec === "chart"
        ? adviceChart()
        : sec === "plan" && D.some((d) => d.goal)
          ? advicePlan()
          : adviceLie());
}

/**
 * v49：アドバイス：スコア計画（コースのホールに goal・plan があるときだけ）。
 * 18ホールの目標の打数・ティーの番手・OB率と、前半・後半・合計。今のホールは太字
 */
function advicePlan() {
  const sum = (a, b) => D.slice(a, b).reduce((t, d) => t + (d.goal || d.p), 0),
    par = (a, b) => D.slice(a, b).reduce((t, d) => t + d.p, 0),
    ob = (d) => ((d.risk || "").match(/OB率 (\d+)%/) || [])[1],
    row = (d, i) =>
      "<tr" +
      (i + 1 === R.cur ? ' class="sum"' : "") +
      "><td>" +
      (i + 1) +
      "</td><td>" +
      d.p +
      "</td><td>" +
      yards(i + 1) +
      "</td><td>" +
      (ob(d) ? ob(d) + "%" : "") +
      "</td><td>" +
      esc(d.club || "") +
      "</td><td><b>" +
      (d.goal || "") +
      "</b></td></tr>",
    head = "<tr><th>H</th><th>パー</th><th>Y</th><th>OB率</th><th>ティー</th><th>目標</th></tr>",
    half = (a, b, nm) =>
      '<tr class="sum"><td colspan="5">' +
      nm +
      "（パー" +
      par(a, b) +
      "）</td><td>" +
      sum(a, b) +
      "</td></tr>";
  return (
    '<section class="card"><div class="h">スコアの計画（' +
    esc(CO.name) +
    "）：合計 " +
    sum(0, 18) +
    "</div>" +
    (CO.notes || []).map((x) => '<p class="note">・' + esc(x) + "</p>").join("") +
    '<div style="overflow-x:auto"><table class="swt" style="font-size:13px">' +
    head +
    D.slice(0, 9).map(row).join("") +
    half(0, 9, "前半") +
    D.slice(9, 18)
      .map((d, i) => row(d, i + 9))
      .join("") +
    half(9, 18, "後半") +
    half(0, 18, "合計") +
    "</table></div>" +
    (CO.facility
      ? '<div class="h" style="margin-top:8px">練習施設（下調べ）</div>' +
        CO.facility.map((x) => '<p class="note">・' + esc(x) + "</p>").join("")
      : "") +
    '<p class="note">ホールごとの組み立ては「ホール」画面の「目標」に出ます。OB率は GDO の統計で、目安です。1回 OB を出すと計画より2打多くなります。</p></section>'
  );
}

/** アドバイス：番手別（使い方、ラフでの扱い、このコースだけの注意） */
function adviceClubs() {
  const light = { lie: "light" },
    tips = CO.clubTips || {},
    L = clubShots();
  return (
    TREND_LEGEND +
    R.clubs
      .map((c) => {
        const a = ADV[c.name];
        return (
          '<section class="card">' +
          clubHead(c.name, c.dist + "Y" + (ng(c, light) ? "" : "・浅いラフ" + eff(c, light) + "Y")) +
          swingDists(c) +
          clubTrendBox(L, c.name) +
          '<div style="font-size:15px;line-height:1.6">' +
          esc(a ? a[1] : "登録した番手です。") +
          "</div>" +
          (clubFacts(c.name)
            ? '<div class="note facts" style="color:var(--fg)">' + esc(clubFacts(c.name)) + "</div>"
            : "") +
          (tips[c.name]
            ? '<div style="font-size:15px;line-height:1.6">このコース：' + esc(tips[c.name]) + "</div>"
            : "") +
          '<div class="note">ラフ：' +
          esc(a ? a[0] : "未設定") +
          "</div></section>"
        );
      })
      .join("") +
    '<p class="note">' +
    esc(ADV_NOTE) +
    "</p>"
  );
}

/** 残り距離ごとの番手の表（t: 見出し、k: 球の場所） */
function bandTable(t, k) {
  return (
    "<div><table><thead><tr><th>" +
    t +
    "</th><th>番手</th></tr></thead><tbody>" +
    bands(k)
      .map((x) => "<tr><td>" + x[0] + '</td><td style="font-weight:700">' + esc(x[1]) + "</td></tr>")
      .join("") +
    "</tbody></table></div>"
  );
}

/** アドバイス：残り距離から番手を選ぶ表と、池・谷越えの決まり、コースのメモ */
function adviceChart() {
  return (
    '<section class="card"><div class="h">残り距離から番手を選ぶ</div><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;align-items:start">' +
    bandTable("FW", "fw") +
    bandTable("浅いラフ", "light") +
    "</div>" +
    note("深いラフは距離に関係なくSWかAWで出します。30Y以内はSWかAWで寄せます。") +
    '</section><section class="card"><div class="h">池・谷を越える時だけ</div><div style="font-size:15px;line-height:1.6">' +
    "距離は転がり込みです。越える距離に<b>20Yを足して</b>番手を選びます（仮のルール）。" +
    (CO.notes || []).map((x) => "<br>" + esc(x)).join("") +
    "</div></section>"
  );
}

/** アドバイス：ラフ・傾斜の考え方 */
function adviceLie() {
  return (
    '<section class="card"><dl>' +
    LIE_GUIDE.map((x) => "<dt>" + esc(x[0]) + "</dt><dd>" + esc(x[1]) + "</dd>").join("") +
    '</dl><p class="note">ラフの割引と傾斜の項目は一般的な目安です。コーチの指示を優先してください。</p></section>'
  );
}

/** 「コーチ」画面を描く（番手別／基本／使い方） */
function coachView() {
  const sec = U.coach || "club";
  const tabs =
    '<section class="card">' +
    subTabs(
      [
        ["club", "番手別"],
        ["base", "基本"],
        ["lesson", "レッスン"],
        ["lect", "講座"],
        ["pro", "プロ動画"],
        ["flow", "使い方"],
        ["word", "用語"],
      ],
      "coach",
      sec,
    ) +
    '<p class="note">' +
    esc(COACH_NOTE) +
    "</p></section>";
  app.innerHTML =
    tabs +
    (sec === "club"
      ? coachClubs()
      : sec === "base"
        ? coachBase()
        : sec === "word"
          ? glossaryView()
          : sec === "lesson"
            ? coachLessons()
            : sec === "lect"
              ? coachLectures()
              : sec === "pro"
                ? coachPro()
                : coachFlow());
  if (sec === "word") glFilter();
}

/** コーチ：番手別の教え */
/**
 * v52：番手の、振りの大きさごとの距離（番手の距離の画面の設定）。本人の依頼「番手別に腰高・ハーフ・スリークォーターの飛距離を載せてほしい」。
 * 入れていない値は目安（スリークォーターの割合など）なので「（仮）」を付ける
 */
function swingDists(c) {
  const wr = waistKind(c) === "rec" ? waistRec(c.name) : null,
    hk = !(c.half > 0),
    item = (nm, y, mark) =>
      '<span style="white-space:nowrap;margin-right:12px">' +
      nm +
      " <b>" +
      y +
      "Y</b>" +
      (mark === true ? "（仮）" : mark || "") +
      "</span>";
  return (
    '<div class="swd" style="font-size:15px;margin:2px 0 6px">' +
    item("腰高", waistOf(c), wr ? "（練習" + wr.n + "球）" : waistKind(c) === "kari") +
    item("ハーフ", halfOf(c), hk) +
    item("スリークォーター", c.dist, false) +
    "</div>"
  );
}

/**
 * v53：番手別にも、飛距離の伸びのグラフ（「番手の距離」の画面と同じ図）。本人の依頼（12/8「番手別にもグラフを」）。
 * L は clubShots() の結果（番手ごとに計算し直さないよう、画面ごとに1回だけ取る）
 */
function clubTrendBox(L, name) {
  const svg = trendSvg(clubSessions(L, name), name);
  return svg ? '<div class="cl" style="border-top:0;padding-top:0;margin-top:0">' + svg + "</div>" : "";
}
const TREND_LEGEND =
  '<p class="note legend">グラフ：<span class="pf">●</span> 練習（フル）　<span class="ph">●</span> 練習（ハーフ）　<span class="pp">●</span> 練習（腰高・スリークォーター・その他）　<span class="co">◆</span> コース（GPS）。縦の線は、真ん中の半分が入る幅。くわしくは「番手の距離」の画面。</p>';

function coachClubs() {
  const L = clubShots();
  return (
    TREND_LEGEND +
    R.clubs
      .map((c) => {
        const t = COACH[c.name];
        if (!t) return "";
        return (
          '<section class="card">' +
          clubHead(c.name, c.dist + "Y") +
          swingDists(c) +
          clubTrendBox(L, c.name) +
          '<ul style="margin:0;padding-left:20px;line-height:1.6">' +
          t.map((x) => "<li>" + esc(x) + "</li>").join("") +
          "</ul></section>"
        );
      })
      .join("")
  );
}

/** コーチ：基本の教え */
function coachBase() {
  return (
    '<section class="card"><div class="h">当日はこの3つだけ</div><ol style="margin:0;padding-left:22px;line-height:1.6">' +
    BASE_TOP3.map((x) => "<li>" + esc(x) + "</li>").join("") +
    '</ol></section><section class="card"><dl>' +
    BASE.map((x) => "<dt>" + esc(x[0]) + "</dt><dd>" + esc(x[1]) + "</dd>").join("") +
    "</dl></section>"
  );
}

/** コーチ：アプリの使い方（1打の流れ） */
function coachFlow() {
  return (
    '<section class="card"><div class="h">1打の流れ</div><ol style="margin:0;padding-left:22px;line-height:1.6">' +
    FLOW.map((x) => "<li><b>" + esc(x[0]) + "</b>：" + esc(x[1]) + "</li>").join("") +
    '</ol><p class="note">押したボタンはその場で保存されます。反映ボタンはありません。</p></section>'
  );
}
