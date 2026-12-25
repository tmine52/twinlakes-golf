/*
 * 「ホール」画面
 *
 * 上から順に：
 *   （お試しモードの枠） → コースの選択（v73：ラウンドの途中はいちばん下） → ホールの選択 → 残り距離と打数 → GPS（オフなら残りの入力欄）
 *   → 次の番手の提案 → 1打を記録する枠（グリーン上ではパットの枠） → 図 → 危険・狙い
 */

/** 「ホール」画面を描く */
function holeView() {
  const n = R.cur,
    d = D[n - 1],
    h = H(n);
  app.innerHTML =
    staleCard() +
    backCard() +
    holeNav(n) +
    preCard(n) +
    nowCard(n, d, h) +
    gpsCard(h) +
    // v73：GPSがオンでもグリーンの座標が無いホールは、残りを手で入れるので、すぐ下に出す
    (R.gps && !d.gc && !R.simple && !h.green ? fixCard() : "") +
    suggestCard(n, h) +
    quickWarn(h) +
    (R.simple ? quickBox(n, h) : h.green && U.edit == null ? puttCard(n, h) : shotCard(n, h)) +
    (R.simple ? "" : feelBox(h)) +
    picCard(n) +
    (R.simple || h.green || fixInline(h) || !d.gc ? "" : fixCard()) +
    mapBox(n) +
    hazardCard(d) +
    (DEMO
      ? ""
      : '<section class="card"><div class="h">操作の練習</div>' +
        note("お試しモードでは、本番の記録を変えずに、番手・到着・OB などを試せます。") +
        '<button class="ghost" data-demo="on" style="width:100%">お試しモードを始める</button></section>');
}

/**
 * ラウンドの始め（1番で、まだ1打もない）に出す案内：プロの動画の見直し（v55）・当日の準備（v59）・控え（v61）。
 * v82：開くと画面1枚分あり、残り距離と番手が隠れるので、1行に折りたたむ。控えがまだのときは、見出しに赤で出す
 */
function preCard(n) {
  if (n !== 1 || roundSummary().n || typeof PRO_TIPS === "undefined") return "";
  const need = bkPending() || !R.bkAt;
  return (
    '<details class="pre" data-keep="pre"' +
    (U.keep && U.keep.pre ? " open" : "") +
    "><summary>ラウンドの前に：動画の見直し" +
    (need ? '・<b style="color:var(--danger)">控えがまだです</b>' : "") +
    '</summary><section class="card"><div class="h">ラウンド前チェック</div>' +
    note(
      "「" +
        esc(PRO_TIPS[0].check.slice(0, 3).join("」「")) +
        "」…。打つ前にプロの動画のポイントを見直します。",
    ) +
    '<button class="ghost" data-gopro="1">プロ動画のポイントを見る</button>' +
    // v59：当日の準備があるコースは、準備の画面へのボタンも出す（v68：その日が過ぎたら出さない。v92：中止なら出さない）
    (CO.prep && !CO.prep.cancel && !(CO.prep.date < ymd())
      ? '<button class="ghost" data-goprep="1" style="margin-top:6px">' + esc(CO.prep.title) + "を見る</button>"
      : "") +
    "</section>" +
    (need ? bkRemind() : "") +
    "</details>"
  );
}

/** 前の日のラウンドの記録が、今のラウンドとして残っているか（残っていれば、その日付） */
function staleRound() {
  const d = roundSummary().n ? roundDate() : null;
  return d && d < ymd() && R.staleOk !== ymd() ? d : null;
}

/** v74：前の日の記録が残っているときの知らせ。気づかずに打ち始めると、2日分が1つのラウンドに混ざるため */
function staleCard() {
  const d = DEMO ? null : staleRound();
  if (!d) return "";
  const m = roundSummary();
  return (
    '<section class="card" id="stale" style="border:2px solid var(--danger)"><p style="margin:0;font-weight:700">' +
    esc(md(d)) +
    " のラウンドの記録（" +
    m.n +
    "ホール・" +
    m.t +
    '打）が残っています。</p><p class="note">このまま打つと、' +
    esc(md(d)) +
    " の記録に足されます。</p>" +
    '<button class="act" data-stale="new">履歴に残して、新しいラウンドを始める</button>' +
    '<div class="two"><button class="ghost" data-rcopy="1">結果をコピー</button>' +
    '<button class="ghost" data-stale="keep">この続きを入れる</button></div></section>'
  );
}

/** v81：まちがえて新しいラウンドを始めたときに、続きへ戻すボタン（新しいほうに記録を入れたら消える） */
function backCard() {
  if (!canBack()) return "";
  const l = R.last;
  return (
    '<section class="card" id="backround"><button class="ghost" data-backr="1">前のラウンド（' +
    (l.rdate ? esc(md(l.rdate)) + "・" : "") +
    l.n +
    "ホール・" +
    l.t +
    "打）の続きに戻す</button></section>"
  );
}

/** ホール画面のいちばん上の、コースの選択欄 */
function courseBar() {
  return (
    '<div style="display:grid;grid-template-columns:auto minmax(0,1fr);gap:8px;align-items:center">' +
    '<label for="csel2" class="note" style="margin:0">コース</label>' +
    '<select id="csel2" aria-label="コース切り替え" style="' +
    STYLE_SELECT +
    '">' +
    courseList()
      .map((c) => optionTag(c.id, c.name, c.id === CO.id))
      .join("") +
    "</select></div>"
  );
}

/** ホールを選ぶ行（◀ 選択欄 ▶）。打数を入れたホールには（打数）を添える */
function holeNav(n) {
  const opts = D.map((x, i) => {
    const v = R.holes[i + 1],
      m = v && touched(v) ? " (" + strokes(v) + ")" : "";
    return optionTag(i + 1, i + 1 + "番 Par" + x.p + m, i + 1 === n);
  }).join("");
  return (
    '<div class="nav"><button data-go="-1" aria-label="前のホール">◀</button><select id="pick" aria-label="ホール選択">' +
    opts +
    '</select><button data-go="1" aria-label="次のホール">▶</button></div>'
  );
}

/** 残り距離と、このホールの打数 */
function nowCard(n, d, h) {
  return (
    '<div class="now"><div><div class="lab">' +
    (h.green ? "グリーン上" : "残り") +
    "　" +
    esc(TN[R.tee]) +
    " " +
    yards(n) +
    "Y" +
    (d.hc ? "・HDCP" + d.hc : "") +
    '</div><div class="rem">' +
    (h.green ? "ON" : rem(n) + "Y") +
    '</div></div><div class="sc">打数<b>' +
    strokes(h) +
    "</b>Par" +
    d.p +
    "</div></div>"
  );
}

/**
 * v73：かんたん入力の合計が入っているホールで、詳しい記録の画面に戻ったときの知らせ。
 * 合計はかんたん入力の数が優先されるので、知らせないと「記録しても打数が増えない」ように見える
 */
function quickWarn(h) {
  if (R.simple || h.quick == null) return "";
  return (
    '<section class="card" id="quickwarn" style="border-color:var(--danger)"><p style="margin:0;font-weight:700">このホールは、かんたん入力の「合計' +
    h.quick +
    '打」を使っています。</p><p class="note">1打ずつ記録しても、合計は増えません。</p>' +
    '<button class="act" data-qclear="1">合計' +
    h.quick +
    "打を消して、1打ずつの記録にする</button></section>"
  );
}

/** 残り距離を手で入れる場面か（GPSがオフで、まだグリーンに乗っていない） */
function fixInline(h) {
  return !R.gps && !R.simple && !h.green;
}

/** GPSの状態と、オン／オフのボタン。v73：GPSがオフのときは、残り距離を入れる欄をここに出す（毎打使うため） */
function gpsCard(h) {
  const btn =
    '<button data-act="gps" class="' + (R.gps ? "" : "off") + '">GPS ' + (R.gps ? "オン" : "オフ") + "</button>";
  if (fixInline(h))
    return (
      '<div class="gps fixrow"><input class="input" id="fix" type="number" inputmode="numeric" min="0" max="700"' +
      ' placeholder="残りYを入力" aria-label="残りヤード（カートナビの数字）">' +
      '<button class="act" data-act="fix">反映</button>' +
      btn +
      '<span id="gpsline" hidden>' +
      esc(gpsLine()) +
      "</span></div>"
    );
  return '<div class="gps"><div class="t" id="gpsline">' + esc(gpsLine()) + "</div>" + btn + "</div>";
}

/**
 * 次の番手の提案（球の場所・振りを押すボタンつき）。
 * v73：番手と距離をいちばん上に。毎打は使わないもの（合計／キャリーの選び方・説明）は折りたたみに入れた
 */
function suggestCard(n, h) {
  const s = suggest(n),
    tip = lieTip(n, h),
    miss = h.green ? "" : recMissLine(s.rec), // v45：勧めた番手の、練習のミス率（番手は変えない）
    much = Number((/ミス (\d+)%/.exec(miss) || [])[1]) >= 25, // v73：ミスが多い番手のときは、折りたたまずに見せる
    // v83：ラフ・バンカーの注意は、折りたたまずに見せる（いちばん要る場面で隠れていた）
    hard = !h.green && !atTee(n) && lieOf(h) !== "fw",
    missLine = miss ? '<div class="n" id="sugmiss" style="margin-top:4px">' + esc(miss) + "</div>" : "";
  return (
    '<div class="sug"><div class="sughead"><div><div class="t">次の番手</div><div class="c">' +
    esc(s.c) +
    "</div></div>" +
    // v67：合計（キャリー＋ラン）を大きく、その下にキャリーを小さく（本人 12/18）
    (s.y
      ? '<div id="sugdst" style="text-align:right;line-height:1.15"><span style="font-size:26px;font-weight:800">' +
        s.y +
        'Y</span><span class="note" style="display:block;font-size:13px;margin:0">キャリー 約' +
        s.cy +
        "Y</span></div>"
      : "") +
    "</div>" +
    (s.w ? '<div class="n" id="sugcarry" style="margin:0 0 4px;font-weight:700">' + esc(s.w) + "</div>" : "") +
    '<div class="n">' +
    esc(s.n) +
    "</div>" +
    (hard && tip
      ? '<div class="n" id="lietip" style="margin-top:4px;font-weight:700">' +
        esc(tip) +
        "</div>" +
        (lieOf(h) === "bunker"
          ? '<button class="ghost" data-lsgo="バンカー" style="width:100%;margin-top:6px">バンカーの教えを見る</button>'
          : "")
      : "") +
    (much ? missLine : "") +
    quickBtn(n, h, s.rec) +
    lieRow(n, h) +
    swingRow(n, h) +
    (h.green ? "" : suggestMore(n, h, hard ? "" : tip, much ? "" : missLine)) +
    "</div>"
  );
}

/**
 * v73：勧めの枠の中のボタン。勧めの番手で打つなら、画面を送らずに1打を記録できる。
 * 打ったあとは、同じ場所が「到着」になる（二度押しで到着にならないよう、main.js で1秒は受け付けない）
 */
function quickBtn(n, h, rec) {
  if (R.simple || h.green || U.edit != null) return '<div style="height:6px"></div>';
  const st = 'style="width:100%;min-height:56px;font-size:17px;margin:8px 0"';
  if (openShot(h)) return '<button class="act" data-arrive="1" ' + st + ">到着（ボールに着いた）</button>";
  // 勧めが「5Uか7I」のように2本以上のときは、番手ごとにボタンを並べる（v75）
  const l = recClubs(rec);
  if (!l.length) return '<div style="height:6px"></div>';
  const no = "（" + strokeNo(h, h.shots.length) + "打目を記録）",
    b = l.map(
      (c) =>
        '<button class="act" data-rec="' + esc(c.name) + '" ' + st + ">" + esc(c.name) + "で打つ" + (l.length > 1 ? "" : no) + "</button>",
    );
  return l.length > 1
    ? '<div style="display:grid;grid-template-columns:repeat(' + Math.min(l.length, 3) + ',minmax(0,1fr));gap:6px">' + b.join("") + "</div>"
    : b[0];
}

/** v73：勧めの説明と、選び方の切り替え（折りたたみ。開いたままにもできる） */
function suggestMore(n, h, tip, missLine) {
  return (
    '<details class="more" data-keep="sug"' +
    (U.keep && U.keep.sug ? " open" : "") +
    "><summary>選び方：" +
    (R.pick === "c" ? "キャリー" : "合計") +
    "・くわしい説明</summary>" +
    choiceRow(PICK, "pick", R.pick, 44, "0 0 4px") + // v67：合計で選ぶ／キャリーで選ぶ
    '<div class="note">' +
    (R.swing === "h"
      ? "ハーフスイングの距離で勧めています。距離がほしいときは、番手を1つ上げます。"
      : R.swing === "w"
        ? "腰高スイングの距離で勧めています。グリーンまわりや、傾斜・林からの短い距離に。"
        : "スリークォーターの距離で勧めています。コーチ：ラウンドはハーフが基本、大きく振るのは1日3〜4回。") +
    (R.pick === "c"
      ? "キャリーで選んでいます（転がりを当てにしません。上り・濡れた芝・手前にバンカーや池があるときに）。"
      : "") +
    "ホールを移ると、ハーフに戻ります。" +
    (R.simple || atTee(n) ? "" : "球の場所は、押すと到着の合図にもなります。") +
    "</div>" +
    (tip ? '<div class="n" style="margin-top:4px;font-weight:700">' + esc(tip) + "</div>" : "") +
    missLine +
    "</details>"
  );
}

/**
 * 番手の勧めに使うスイングの切り替え（スリークォーター／ハーフ／腰高）。グリーンの上では出さない。
 * v44：ティーでも出す（前は隠れたまま前のホールの選択が効いていた）。ホールを移るとハーフに戻る（record.js の moveTo）。
 * 今日の大振り（スリークォーターで打った回数）も出す（コーチ：大きく振るのは1日3〜4回）
 */
function swingRow(n, h) {
  if (h.green) return "";
  const big = bigSwings();
  return (
    choiceRow(SWING, "swing", R.swing, 44, "0 0 4px") +
    '<div id="bigsw" class="note" style="margin:0;font-weight:700' +
    (big >= 4 ? ";color:var(--danger)" : "") +
    '">今日の大振り（スリークォーター）：' +
    big +
    "回" +
    (big >= 4 ? "。もう目安の4回です。ここからはハーフで。" : "") +
    "</div>"
  );
}

/** 球の場所を押すボタンの行（球に着いた合図） */
function lieRow(n, h) {
  if (R.simple || h.green || atTee(n)) return "";
  return choiceRow(LIE, "lie", lieOf(h), 44, "0 0 4px");
}

/** 打数の入力（◀ ▶ で何打目かを選び、番手・結果・到着を押す） */
function shotCard(n, h) {
  const i = slotOf(h),
    s = h.shots[i] || null,
    last = i === h.shots.length - 1,
    open = s && s === openShot(h),
    no = strokeNo(h, i),
    recs = !s ? recClubs(suggest(n).rec) : []; // 提案している番手（新しい打のときだけ印を付ける）
  const clubs = byDist()
    .slice()
    .reverse()
    .map((c) => {
      const on = s && s.c === c.name,
        isRec = recs.indexOf(c) >= 0,
        off = !s && ng(c, h);
      return (
        '<button data-club="' +
        esc(c.name) +
        '" class="' +
        (on ? "sel " : "") +
        (isRec ? "rec" : "") +
        '"' +
        (off ? ' style="background:none;border-style:dashed"' : "") +
        ">" +
        esc(c.name) +
        "<small>" +
        (off ? "使わない" : eff(c, h) + "Y") +
        "</small></button>"
      );
    })
    .join("");
  const state = !s
    ? ""
    : open
      ? esc(s.c) + "で記録しました。ボールに着いたら「到着」を押します。"
      : (s.r === "add" ? "番手なし" : esc(s.c)) +
        (s.r === "ok" ? "" : "・" + esc(resLabel(s))) +
        (s.dist ? "・" + s.dist + "Y" : "") +
        "（記録ずみ。番手や結果を押すと直せます）";
  const arriveBtn = open
    ? '<button class="act" data-arrive="1" style="width:100%;min-height:60px;font-size:18px">到着（ボールに着いた）</button>'
    : '<button class="ghost" disabled style="width:100%;min-height:60px;font-size:16px;opacity:.5">到着（' +
      (!s ? "番手を押して打ったあとに押せます" : "この打は到着ずみです") +
      "）</button>";
  return (
    '<section class="card" id="strokecard" style="border:2px solid var(--accent)">' +
    '<div class="hole-nav" style="display:grid;grid-template-columns:64px 1fr 64px;gap:8px;align-items:center">' +
    '<button class="ghost" data-sk="-1" style="min-height:56px;font-size:22px"' +
    (i === 0 ? " disabled" : "") +
    ">◀</button>" +
    '<div style="text-align:center"><div id="strokeno" style="font-size:28px;font-weight:700">' +
    no +
    '打目</div><div class="note" style="margin:0">' +
    (s ? "記録ずみ " + (i + 1) + "/" + h.shots.length : "次の打") +
    "</div></div>" +
    '<button class="ghost" data-sk="1" style="min-height:56px;font-size:22px"' +
    (!s ? " disabled" : "") +
    ">▶</button></div>" +
    (state ? '<p class="note" id="strokestate" style="margin:0;color:var(--fg)">' + state + "</p>" : "") +
    (open ? arriveBtn : "") + // v73：打ったあとに次に押すのは「到着」なので、番手より上に出す
    '<div class="h" style="font-size:14px">' +
    (s ? "番手（押すと直せます）" : "番手（打つ前に押す）") +
    "</div>" +
    '<div class="clubs">' +
    clubs +
    "</div>" +
    (s && s.r !== "add" && s.r !== "f4"
      ? '<div class="h" style="font-size:14px">この打の振り（押すと直せます）</div>' +
        choiceRow(SWING, "shotsw", s.sw || null, 44, "0 0 8px")
      : "") +
    (open ? "" : arriveBtn) +
    (s && s.r !== "add" && s.r !== "f4" ? resultBox(n, h, i) : !s ? f4Box(n) : "") +
    (s
      ? '<div class="two"><button class="ghost" data-del="1" style="color:var(--danger)">この打を消す</button>' +
        (h.green
          ? '<button class="act" data-edend="1">パットの入力に戻る</button>'
          : last
            ? '<button class="act" data-act="green">グリーンに乗った</button>'
            : '<button class="ghost" data-edend="1">いちばん新しい打へ</button>') +
        "</div>"
      : '<div class="two"><button class="ghost" data-add="1">番手なしで1打足す</button><button class="act" data-act="green">グリーンに乗った</button></div>') +
    shotLog(h, i < h.shots.length ? i : null) +
    undoDelBtn() +
    '<button class="ghost" data-simple="1" style="width:100%">かんたん入力（合計打数だけ）</button>' +
    "</section>"
  );
}

/** 結果のボタン（OB・池・ロスト・空振り）。i 番目の打に付ける */
function resultBox(n, h, i) {
  const s = h.shots[i];
  const cur = s.r === "ob" ? s.k || "ob" : s.r === "miss" ? "miss" : null;
  return (
    '<div class="h" style="font-size:14px">結果（ふつうに打てた時は押さない）</div><div class="res r4">' +
    RESULTS.map(
      (x) =>
        '<button data-res="' +
        x[0] +
        '" class="' +
        (cur === x[0] ? "warn" : "off") +
        '">' +
        x[1] +
        "</button>",
    ).join("") +
    (i === h.shots.length - 1 ? f4Btn(n) : "") +
    "</div>" +
    (i === h.shots.length - 1 ? f4Box(n) : "") +
    note("OB・池・ロストは1打罰で、次は同じ場所から。もう一度押すと取り消せます。", ' style="margin:0"') +
    (i === h.shots.length - 1 && s.r === "ok" ? clubNotes(s.c) : "")
  );
}

/** その番手の注意（番手の使い方・このコースの注意・コーチの教え） */
function clubNotes(c) {
  const courseTip = CO.clubTips && CO.clubTips[c];
  return (
    (ADV[c] ? '<p class="note" style="color:var(--fg)">' + esc(ADV[c][1]) + "</p>" : "") +
    (courseTip ? '<p class="note" style="color:var(--fg)">このコース：' + esc(courseTip) + "</p>" : "") +
    (COACH[c] ? '<p class="note">コーチ：' + esc(COACH[c][0]) + "</p>" : "")
  );
}

/** v81：消した打を元に戻すボタン（消したあとに何か記録したら出さない） */
function undoDelBtn() {
  return canUndoDel() ? '<button class="ghost" data-delundo="1" style="width:100%">消した打を元に戻す</button>' : "";
}

/** このホールで記録した打の一覧（押すと、その打を直せる） */
function shotLog(h, ed) {
  if (!h.shots.length) return "";
  return (
    '<div class="note" style="margin:0">記録した打（押すと、その打へ移ります）</div><div class="log">' +
    h.shots
      .map(
        (x, i) =>
          '<button data-ed="' +
          i +
          '"' +
          (ed === i ? ' class="on"' : "") +
          ">" +
          (i + 1) +
          ". " +
          (x.r === "add" ? "" : esc(x.c) + " ") +
          (x.r === "ok" ? "" : resLabel(x)) +
          (x.lie === "bunker" ? "（バンカー）" : "") +
          (x.dist ? "・" + x.dist + "Y" : "") +
          "</button>",
      )
      .join("") +
    "</div>"
  );
}

/** 前進ティーのボタン（1打目だけ出る） */
function f4Btn(n) {
  return f4Open(n)
    ? '<button class="mid" style="grid-column:1/-1;background:var(--soft);color:var(--fg)" data-f4="1">前進' +
        f4T(n) +
        "打（特設ティーへ）</button>"
    : "";
}

/** 前進ティーの残り距離を入れる欄 */
function f4Box(n) {
  if (!U.f4 || !f4Open(n)) return "";
  return (
    '<div class="row"><input class="input" id="f4y" type="number" inputmode="numeric" min="0" max="700" value="' +
    Math.min(150, rem(n)) +
    '" aria-label="特設ティーからの残りヤード"><button class="act" data-f4go="1">反映</button></div><p class="note">特設ティーからグリーンまでの距離を入れます。次が' +
    f4T(n) +
    "打目になるよう打数を直します。使えるかはコースのルールで確認してください。</p>"
  );
}

/** このホールのあとに回るホール。18番の次は1番（IN スタート）。もう記録があれば回り終わりなので 0（v82） */
function afterHole(n) {
  const m = (n % 18) + 1;
  return R.holes[m] && touched(R.holes[m]) ? 0 : n === 18 && ![10, 11, 12].every((k) => R.holes[k] && touched(R.holes[k])) ? 0 : m;
}

/** グリーン上：パットを数える枠。ショットとパットの内訳も見せる */
function puttCard(n, h) {
  return (
    '<section class="card"><div class="h">パット ' +
    h.putts +
    '</div><div class="two"><button class="ghost" data-putt="-1">1減らす</button><button class="act" data-putt="1">パットを記録</button></div>' +
    // v82：入ったら、画面の上まで戻らずに次のホールへ
    (h.putts > 0
      ? '<button class="ghost" id="nexthole" data-holed="' + afterHole(n) + '" style="width:100%">カップに入った → ' + (afterHole(n) ? afterHole(n) + "番へ" : "スコアを見る") + "</button>"
      : "") +
    '<p class="note" id="breakdown" style="color:var(--fg)">内訳：ショット ' +
    shotStrokes(h) +
    "打 ＋ パット " +
    h.putts +
    "打 ＝ " +
    strokes(h) +
    "打</p>" +
    stepper("ティーからグリーンに乗るまで（罰打を含む）", shotStrokes(h), "gs", false) +
    note("記録しそこねた打があれば、ここで合わせます。＋は番手なしの1打を足し、−は最後の打から消します。") +
    shotLog(h, null) +
    undoDelBtn() +
    '<button class="ghost" data-act="ungreen">グリーンを外れた（戻す）</button>' +
    (D[n - 1].gc || R.gps ? greenFixBox(n) : "") +
    "</section>"
  );
}

/** グリーンの位置を登録し直す欄 */
function greenFixBox(n) {
  const f = gFix()[n];
  return (
    '<button class="ghost" data-gfix="1">ここをグリーン中央として登録</button>' +
    (f ? '<button class="link" data-gunfix="1">登録を取り消す（元の位置に戻す）</button>' : "") +
    '<p class="note">' +
    (f
      ? "このホールのグリーンは、登録した位置を使っています。"
      : "残り距離がずれていた時だけ押します。グリーンの真ん中に立って押すと、次回からその位置で測ります。") +
    "</p>"
  );
}

/** 残り距離を手で直す欄（カートナビの数字を入れる） */
function fixCard() {
  return card(
    "残り距離を手入力",
    '<div class="row"><input class="input" id="fix" type="number" inputmode="numeric" min="0" max="700"' +
      ' placeholder="カートナビのY" aria-label="残りヤード"><button class="act" data-act="fix">反映</button></div>',
  );
}

/** かんたん入力：合計打数と、そのうちのパット数だけを入れる欄 */
function quickBox(n, h) {
  const d = D[n - 1],
    v = h.quick != null ? h.quick : strokes(h);
  return (
    '<section class="card">' +
    stepper("このホールの合計打数", v || "-", "q", true) +
    stepper("うちパット", h.putts, "qp", false) +
    '<div class="two"><button class="ghost" data-qclear="1"' +
    (h.quick == null ? " disabled" : "") +
    '>入力を消す</button><button class="act" data-go="1">次のホールへ</button></div><p class="note">未入力の時は最初の＋でPar' +
    d.p +
    'になります。ここの数字は詳しい記録より優先します。パットは分かる時だけ入れます。</p><button class="ghost" data-simple="0">詳しい記録に戻す</button></section>'
  );
}

/** 今の1打の感触（方向・当たり）を押す欄 */
function feelBox(h) {
  const s = h.shots[h.shots.length - 1];
  if (!s || s.r === "miss" || s.r === "add") return "";
  return (
    '<section class="card">' +
    '<div class="h">今の1打の感触（' +
    esc(s.c) +
    (s.dist ? "・実測" + s.dist + "Y" : "") +
    "）</div>" +
    choiceRow(DIR, "fd", s.dir, 44) +
    choiceRow(HIT, "fh", s.hit, 44) +
    '<p class="note">押さなくても打数は記録されています。もう一度押すと取り消せます。</p></section>'
  );
}

/** v49：目標の打数とその呼び名（例「6（ダブルボギー）」） */
function goalText(d, n) {
  const g = n || d.goal,
    nm = ["パー", "ボギー", "ダブルボギー", "トリプルボギー"][g - d.p];
  return g + (nm ? "（" + nm + "）" : "");
}

/** v65：マイパー（パー＋CO.mypar。12/13 大塩コーチ「どのホールもパーに1を足して考える」）。無いコースは 0 */
function myPar(d) {
  return CO.mypar ? d.p + CO.mypar : 0;
}

/** v65：マイパーとその呼び名（例「5（ボギー）」） */
function myParText(d) {
  return goalText(d, myPar(d));
}

/** このホールの目標・危険・狙い・グリーン周り */
function hazardCard(d) {
  const rows = [
    // v49：スコアの計画（コースに goal があるときだけ）。v65：マイパー（コーチの考え）があれば「マイパー◯・上限◯」
    ["目標", d.goal ? (CO.mypar ? "マイパー " + myParText(d) + "・上限 " : "") + goalText(d) + (d.plan ? "：" + d.plan : "") : ""],
    ["危険", d.risk],
    ["狙い", d.aim],
    ["グリーン周り", d.green],
  ].filter((x) => x[1]);
  if (!rows.length) return "";
  return (
    '<section class="card"><dl>' +
    rows.map((x) => "<dt>" + x[0] + "</dt><dd>" + esc(x[1]) + "</dd>").join("") +
    "</dl></section>"
  );
}

/** お試しモード中に、全画面の上へ出す枠（ホール画面では、立つ場所を動かすボタンつき） */
function demoBar() {
  const b = (k, t) =>
    '<button class="ghost" style="min-height:44px;font-size:14px;padding:0 2px" data-sim="' +
    k +
    '">' +
    t +
    "</button>";
  let move = "";
  if (U.view === "hole")
    move = R.gps
      ? '<div class="h">お試しの現在地（GPSの代わり）</div><div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:4px">' +
        b("tee", "ティー") +
        b("fwd", "50Y進む") +
        b("near", "残り30Y") +
        b("green", "グリーン上") +
        "</div>" +
        note(
          "ボタンで立つ場所を動かすと、コースを歩いた時と同じように残り距離と提案が変わります。" +
            "下のホール図をタップして、好きな場所に立つこともできます。",
          ' style="margin:0"',
        )
      : note("下の「GPS」をオンにすると、立つ場所をボタンで動かして試せます。", ' style="margin:0"');
  return card(
    "",
    '<div style="display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px;align-items:center">' +
      '<div><b>お試しモード中</b><div class="note" style="margin:0">ここでの操作は本番の記録に残りません。</div></div>' +
      '<button class="ghost" style="min-height:44px;padding:0 10px" data-demo="off">終わる</button></div>' +
      move,
    ' style="border:2px solid #d97706"',
  );
}
