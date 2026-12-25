/*
 * 「アドバイス」画面と「コーチ」画面
 *
 * 文そのものは advice.js にあります。ここは並べ方だけ。
 */

/** 画面の中の切り替えボタン（3つ並び）。items: [[値, 表示], …]、attr: data-◯◯ の名前 */
function subTabs(items, attr, cur) {
  return (
    '<div style="display:grid;grid-template-columns:repeat(' +
    (items.length > 6 ? 4 : items.length > 4 ? 3 : items.length) + // v44：6つは3列×2段、v55：7つ以上は4列、v59：5つも3列（スマホの幅に収める）
    ',minmax(0,1fr));gap:6px">' +
    items
      .map(
        (x) =>
          '<button class="' +
          (cur === x[0] ? "act" : "ghost") +
          '" style="white-space:nowrap;font-size:clamp(11px,3.7vw,14px);padding:0 1px" data-' +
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
      ]
        .concat(D.some((d) => d.goal) ? [["plan", "スコア計画"]] : []) // v49：計画のあるコースだけ
        .concat(CO.prep ? [["prep", "当日準備"]] : []), // v59：当日の準備があるコースだけ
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
          : sec === "prep" && CO.prep
            ? advicePrep()
            : adviceLie());
}

/**
 * v49：アドバイス：スコア計画（コースのホールに goal・plan があるときだけ）。
 * 18ホールの目標の打数・ティーの番手・OB率と、前半・後半・合計。今のホールは太字
 */
function advicePlan() {
  const sum = (a, b) => D.slice(a, b).reduce((t, d) => t + (d.goal || d.p), 0),
    my = !!CO.mypar, // v65：マイパー（コーチの考え）の列
    mys = (a, b) => D.slice(a, b).reduce((t, d) => t + myPar(d), 0),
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
      (my ? myPar(d) + "</b></td><td>" : "") +
      (d.goal || "") +
      (my ? "" : "</b>") +
      "</td></tr>",
    head =
      "<tr><th>H</th><th>パー</th><th>Y</th><th>OB率</th><th>ティー</th>" +
      (my ? "<th>マイパー</th><th>上限</th>" : "<th>目標</th>") +
      "</tr>",
    half = (a, b, nm) =>
      '<tr class="sum"><td colspan="5">' +
      nm +
      "（パー" +
      par(a, b) +
      "）</td><td>" +
      (my ? mys(a, b) + "</td><td>" : "") +
      sum(a, b) +
      "</td></tr>";
  return (
    '<section class="card"><div class="h">スコアの計画（' +
    esc(CO.name) +
    "）：" +
    (my ? "マイパー " + mys(0, 18) + "・上限 " + sum(0, 18) : "合計 " + sum(0, 18)) +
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

/** v59：当日の準備のチェック（コースごと）。R.prep[コースid] = { c: {チェックid: 1}, pt: {"3歩": "メモ"}, ph: {番号: 1} } */
function prepState() {
  if (!R.prep || typeof R.prep !== "object" || Array.isArray(R.prep)) R.prep = {};
  const s = R.prep[CO.id] || (R.prep[CO.id] = {});
  ["c", "pt", "ph"].forEach((k) => {
    if (!s[k] || typeof s[k] !== "object" || Array.isArray(s[k])) s[k] = {};
  });
  return s;
}

/** v59：チェックの1行（押すと ✓ が付く。もう一度押すと外れる） */
function prepBox(key, text, on) {
  return (
    '<button class="' +
    (on ? "act" : "ghost") +
    '" style="display:block;width:100%;text-align:left;white-space:normal;height:auto;min-height:44px;padding:8px 10px;margin:4px 0;font-size:14px;line-height:1.5" data-prep="' +
    key +
    '" aria-pressed="' +
    !!on +
    '">' +
    (on ? "✓ " : "□ ") +
    esc(text) +
    "</button>"
  );
}

/**
 * v59：アドバイス：当日の準備（コースに prep があるときだけ）。
 * 本人の依頼（12/12）「12/22 当日の準備を1枚にまとめる」。時刻・練習でやること・パターの歩数のメモ・ブログ用の写真・作戦を1枚に
 */
function advicePrep() {
  const p = CO.prep,
    s = prepState(),
    goal = D.reduce((t, d) => t + (d.goal || d.p), 0),
    mys = D.reduce((t, d) => t + myPar(d), 0),
    ut = D.map((d, i) => (/UT|4U|5U/.test(d.club || "") ? i + 1 : 0)).filter((x) => x),
    done = p.check.filter((x) => s.c[x[0]]).length + p.photos.filter((x, i) => s.ph[i]).length,
    all = p.check.length + p.photos.length;
  return (
    '<section class="card" id="prep"><div class="h">' +
    esc(p.title) +
    "（" +
    esc(CO.name) +
    '）</div><p class="note">チェック ' +
    done +
    "/" +
    all +
    "。押すと ✓ が付きます（もう一度押すと外れます）。</p>" +
    (p.cancel // v92：中止になったラウンド
      ? '<p class="note" id="prepcancel" style="font-weight:700;color:var(--danger)">' +
        esc(p.cancel) +
        '</p><p class="note">中身は次のラウンド用に残してあります。日付と時刻は、中止になった日のものです。</p>'
      : p.date < ymd() // v68：終わったラウンド
      ? '<p class="note" id="prepdone" style="font-weight:700">このラウンドの日は過ぎました。チェックとメモは残してあります。</p>'
      : "") +
    '<p class="note" style="font-weight:700">いちばん大事：傾斜の打ち方（このページのいちばん下）。練習場でも、ボールの位置と短く・長く持つのを確かめておきます。</p>' +
    '<div class="h" style="margin-top:8px">時刻' +
    (p.cancel ? "（中止になった日の予定）" : "") +
    "</div>" +
    '<table class="swt" style="font-size:14px">' +
    p.times
      .map(
        (t) =>
          '<tr><td style="white-space:nowrap"><b>' +
          esc(t[0]) +
          '</b></td><td style="text-align:left">' +
          esc(t[1]) +
          "</td></tr>",
      )
      .join("") +
    "</table>" +
    // v62：直前のレッスンの「次に意識すること」（ラウンドでも使う）
    (typeof LESSONS !== "undefined" && LESSONS[0]
      ? '<div class="h" style="margin-top:10px">直前のレッスン（' +
        esc(lsDay(LESSONS[0])) +
        "）で意識すること</div>" +
        '<ul style="margin:4px 0 8px;padding-left:20px;line-height:1.6">' +
        LESSONS[0].next.map((x) => "<li>" + esc(x) + "</li>").join("") +
        "</ul>"
      : "") +
    '<div class="h" style="margin-top:10px">着いてからの練習</div>' +
    p.check.map((x) => prepBox("c:" + x[0], x[1], s.c[x[0]])).join("") +
    '<div class="h" style="margin-top:10px">パターの距離（3歩・5歩・10歩）</div>' +
    '<p class="note">打ってみて、強さや転がり方を書いておきます（例：「5歩は思ったより強め」）。</p>' +
    p.putt
      .map(
        (k) =>
          '<label style="display:block;margin:6px 0"><b>' +
          esc(k) +
          '</b> <input type="text" maxlength="60" style="width:100%;font-size:16px;padding:6px" data-pputt="' +
          esc(k) +
          '" value="' +
          esc(s.pt[k] || "") +
          '" placeholder="強さ・転がりのメモ"></label>',
      )
      .join("") +
    '<div class="h" style="margin-top:10px">写真（ブログ用）</div>' +
    p.photos.map((x, i) => prepBox("ph:" + i, x, s.ph[i])).join("") +
    '<div class="h" style="margin-top:10px">作戦（くわしくは「スコア計画」）</div>' +
    (CO.mypar
      ? '<p class="note">・大塩コーチの考え方：どのホールもパーに1を足した「マイパー」で考える（パー3なら4、パー4なら5、パー5なら6）。マイパーの合計 ' +
        mys +
        "</p>" +
        '<p class="note">・上限はダブルボギー（合計 ' +
        goal +
        "。110 以下まで予備 " +
        (110 - goal) +
        "打）。ボギーオン → 2パット。3パットでも上限に収まる。取り返そうとしない</p>"
      : '<p class="note">・目標 ' + goal + "（110 以下）</p>") +
    (ut.length
      ? '<p class="note">・ティーを UT（4U・5U、ティーは低め）で打つホール：' + ut.join("・") + "番</p>"
      : "") +
    (CO.facility ? CO.facility.map((x) => '<p class="note">・' + esc(x) + "</p>").join("") : "") +
    '<button class="ghost" data-gopro="1" style="margin-top:8px">プロ動画のポイントを見る</button>' +
    "</section>" +
    bkRemind() +
    slopeCard()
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
      .map((x) => {
        const c = R.clubs.find((y) => y.name === x[1]),
          g = c && distGaps().find((y) => y.name === c.name && y.sw === R.swing && y.now > y.y);
        // v77：設定が練習の記録より10Y以上長い番手は、記録の距離も出す
        return (
          "<tr><td>" + x[0] + '</td><td><b>' + esc(x[1]) + "</b>" +
          (g ? '<br><small style="color:var(--danger)">記録では約' + g.y + "Y</small>" : "") + "</td></tr>"
        );
      })
      .join("") +
    "</tbody></table></div>"
  );
}

/** アドバイス：残り距離から番手を選ぶ表と、池・谷越えの決まり、コースのメモ */
function adviceChart() {
  return (
    '<section class="card"><div class="h">残り距離から番手を選ぶ（' + SWING[R.swing] + 'の距離）</div>' +
    choiceRow(SWING, "swing", R.swing, 44) + // v77：どの振りの距離か分かるように、切り替えも付ける
    '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;align-items:start">' +
    bandTable("FW", "fw") +
    bandTable("浅いラフ", "light") +
    "</div>" +
    note("深いラフは距離に関係なくSWかAWで出します。30Y以内はSWかAWで寄せます。振りを変えると、ホール画面の勧めも変わります。赤い字は、設定が練習の記録より10Y以上長い番手です。") +
    '</section><section class="card"><div class="h">池・谷を越える時だけ</div><div style="font-size:15px;line-height:1.6">' +
    "距離は転がり込みです。越える距離に<b>20Yを足して</b>番手を選びます（仮のルール）。" +
    (CO.notes || []).map((x) => "<br>" + esc(x)).join("") +
    "</div></section>"
  );
}

/**
 * v61：傾斜の打ち方の図（正面から見た簡単な絵）。目標は右（正面から見ると、打つ人の左足が右側）。
 * 青：ボールの位置・斜面と平行の目安（そうする所）。赤：出やすいミス。つま先上がり・下がりは、横から見た小さな図も添える
 */
function slopeSvg(id) {
  const W = 240,
    tilt = id === "leftup" ? 24 : id === "leftdown" ? -24 : 0, // 地面の傾き（プラス＝右＝目標の側が高い）
    gy = (x) => 150 + (tilt * (W / 2 - x)) / W, // その x の地面の高さ
    rf = 92,
    lf = 148, // 右足・左足の x
    hipY = (gy(rf) + gy(lf)) / 2 - 58,
    sh = tilt / 5, // 肩の傾き（斜面と平行）
    shY = hipY - 36,
    head = shY - 16,
    ballX = id === "toeup" ? 108 : id === "toedown" ? 132 : 104,
    ballY = gy(ballX) - 5,
    handX = 120,
    handY = hipY + 14,
    eyeX = id === "toedown" ? 126 : 114,
    blue = "var(--accent)",
    red = "var(--danger)",
    ink = "var(--fg)",
    line = (x1, y1, x2, y2, c, w, dash) =>
      '<line x1="' +
      x1 +
      '" y1="' +
      y1 +
      '" x2="' +
      x2 +
      '" y2="' +
      y2 +
      '" stroke="' +
      c +
      '" stroke-width="' +
      (w || 3) +
      '"' +
      (dash ? ' stroke-dasharray="4 3"' : "") +
      ' stroke-linecap="round"/>',
    text = (x, y, s, c, anchor) =>
      '<text x="' +
      x +
      '" y="' +
      y +
      '" font-size="11" fill="' +
      (c || ink) +
      '" text-anchor="' +
      (anchor || "middle") +
      '">' +
      esc(s) +
      "</text>";
  let g =
    // 地面と足
    line(10, gy(10), W - 10, gy(W - 10), "var(--good)", 4) +
    line(rf - 10, gy(rf - 10) - 3, rf + 10, gy(rf + 10) - 3, ink, 5) +
    line(lf - 10, gy(lf - 10) - 3, lf + 10, gy(lf + 10) - 3, ink, 5) +
    // 脚・胴・肩・頭
    line(rf, gy(rf) - 6, 112, hipY, ink) +
    line(lf, gy(lf) - 6, 128, hipY, ink) +
    line(120, hipY, 120, shY, ink) +
    line(100, shY + sh, 140, shY - sh, ink) +
    '<circle cx="120" cy="' +
    head +
    '" r="12" fill="none" stroke="' +
    ink +
    '" stroke-width="3"/>' +
    '<circle cx="114" cy="' +
    (head - 1) +
    '" r="1.8" fill="' +
    ink +
    '"/><circle cx="126" cy="' +
    (head - 1) +
    '" r="1.8" fill="' +
    ink +
    '"/>' +
    // 腕とクラブ
    line(100, shY + sh, handX, handY, ink) +
    line(140, shY - sh, handX, handY, ink) +
    line(handX, handY, ballX + 4, ballY + 2, "var(--muted)", 2) +
    // ボール
    '<circle cx="' +
    ballX +
    '" cy="' +
    ballY +
    '" r="5" fill="#fff" stroke="' +
    ink +
    '" stroke-width="1.5"/>' +
    text(rf, gy(rf) + 16, "右足") +
    text(lf, gy(lf) + 16, "左足") +
    text(W - 12, 18, "目標 →", "var(--muted)", "end");
  if (id === "toeup" || id === "toedown") {
    // 目からボールへの青い点線（右目か左目の延長線上）
    g +=
      line(eyeX, head + 2, ballX, ballY - 6, blue, 2, true) +
      text(12, gy(12) - 12, "● ボールは" + (id === "toeup" ? "右目の下" : "左目の下"), blue, "start");
    // 横から見た小さな図
    const up = id === "toeup";
    g +=
      '<rect x="6" y="6" width="74" height="54" rx="6" fill="var(--soft)"/>' +
      text(43, 18, "横から見ると", "var(--muted)") +
      line(12, up ? 54 : 34, 74, up ? 34 : 54, "var(--good)", 3) +
      line(22, (up ? 54 : 34) - 18 + (up ? -3 : 3), 22, (up ? 54 : 34) - 3, ink, 3) +
      '<circle cx="22" cy="' +
      ((up ? 54 : 34) - 22) +
      '" r="4" fill="none" stroke="' +
      ink +
      '" stroke-width="2"/>' +
      '<circle cx="58" cy="' +
      ((up ? 40 : 48) - 4) +
      '" r="3.5" fill="#fff" stroke="' +
      ink +
      '" stroke-width="1.5"/>';
    g += text(handX + 28, handY - 2, up ? "短く持つ" : "長く持つ", blue, "start");
  } else {
    // 肩と腰を斜面と平行に（青の点線）
    g +=
      line(84, shY + sh * 1.8, 156, shY - sh * 1.8, blue, 2, true) +
      text(176, shY - sh * 2 - 4, "斜面と平行", blue, "start");
    g += text(12, Math.min(gy(12), gy(W - 12)) - 34, "● ボールは右足寄り", blue, "start");
  }
  g += text(W / 2, 194, (SLOPE_TIPS.find((x) => x[0] === id) || [])[3] || "", red);
  return (
    '<svg viewBox="0 0 ' +
    W +
    ' 202" role="img" aria-label="' +
    esc((SLOPE_TIPS.find((x) => x[0] === id) || [])[1] || "") +
    'の構えの図" style="width:100%;max-width:320px;display:block;margin:6px auto">' +
    g +
    "</svg>"
  );
}

/** v61：傾斜の打ち方（コーチの教え）を、図と文で1枚に */
function slopeCard() {
  if (typeof SLOPE_TIPS === "undefined") return "";
  return (
    '<section class="card" id="slope"><div class="h">傾斜の打ち方（コーチの教え）</div>' +
    SLOPE_COMMON.map((x) => '<p class="note">・' + esc(x) + "</p>").join("") +
    SLOPE_TIPS.map(
      (t) =>
        '<div style="border-top:1px solid var(--line);margin-top:10px;padding-top:8px"><div class="t" style="font-weight:700;font-size:16px">' +
        esc(t[1]) +
        '</div><p class="note" style="margin:2px 0">' +
        esc(t[2]) +
        "</p>" +
        slopeSvg(t[0]) +
        '<table class="swt" style="font-size:14px"><tr><td style="white-space:nowrap">ボール</td><td style="text-align:left"><b>' +
        esc(t[4]) +
        '</b></td></tr><tr><td style="white-space:nowrap">持ち方</td><td style="text-align:left">' +
        esc(t[5]) +
        '</td></tr><tr><td style="white-space:nowrap">振り方</td><td style="text-align:left">' +
        esc(t[6]) +
        '</td></tr><tr><td style="white-space:nowrap">出やすい球</td><td style="text-align:left;color:var(--danger)">' +
        esc(t[3]) +
        "</td></tr></table></div>",
    ).join("") +
    '<p class="note">図は正面から見た目安です（目標は右）。青はそうする所、赤は出やすいミスです。</p></section>'
  );
}

/** アドバイス：ラフ・傾斜の考え方 */
function adviceLie() {
  return (
    slopeCard() + // v61：コーチの教えの傾斜の打ち方を先に
    '<section class="card"><dl>' +
    LIE_GUIDE.map((x) => "<dt>" + esc(x[0]) + "</dt><dd>" + esc(x[1]) + "</dd>").join("") +
    '</dl><p class="note">ラフの割引と傾斜の項目は一般的な目安です。上の「傾斜の打ち方（コーチの教え）」を優先してください。</p></section>'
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
        ["menu", "次の練習"], // v72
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
    // v85：出典の注記は、番手別・基本のものなので、その2つの画面だけに出す
    (sec === "club" || sec === "base" ? '<p class="note">' + esc(COACH_NOTE) + "</p>" : "") +
    "</section>";
  app.innerHTML =
    tabs +
    (sec === "club"
      ? coachClubs()
      : sec === "menu"
        ? coachMenu()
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
  if (sec === "lesson") lsFilter();
}

/** コーチ：番手別の教え */
/**
 * v52：番手の、振りの大きさごとの距離（番手の距離の画面の設定）。本人の依頼「番手別に腰高・ハーフ・スリークォーターの飛距離を載せてほしい」。
 * 入れていない値は目安（スリークォーターの割合など）なので「（仮）」を付ける
 */
function swingDists(c) {
  const wr = waistKind(c) === "rec" ? waistRec(c.name) : null,
    hk = !(c.half > 0),
    item = (nm, y, mark, sw) =>
      '<span style="display:inline-block;white-space:nowrap;margin-right:12px;vertical-align:top">' +
      nm +
      " <b>" +
      y +
      "Y</b>" +
      (mark === true ? "（仮）" : mark || "") +
      // v67：その下にキャリー（小さく）
      '<small class="cy" style="display:block;font-size:12px;color:var(--muted)">キャリー 約' +
      carryOf(c, sw) +
      "Y</small></span>";
  return (
    '<div class="swd" style="font-size:15px;margin:2px 0 6px">' +
    item(
      "腰高",
      waistOf(c),
      wr ? "（練習" + wr.n + "球）" : waistKind(c) === "est" ? "（推定）" : waistKind(c) === "kari",
      "w",
    ) +
    item("ハーフ", halfOf(c), hk, "h") +
    item("スリークォーター", c.dist, false, "f") +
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
