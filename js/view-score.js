/*
 * 「スコア」画面：スコア表、結果を送る、番手別の傾向、履歴
 */

/** 表の1行を作る（cells: セルの中身の並び、attrs: tr に付ける属性） */
function tableRow(cells, attrs) {
  return "<tr" + (attrs || "") + ">" + cells.map((c) => "<td>" + c + "</td>").join("") + "</tr>";
}

/** 複数行に書ける読み取り専用の枠（長押しでコピーするための表示用） */
function textBox(id, text, label) {
  return (
    '<textarea id="' +
    id +
    '" readonly rows="6" aria-label="' +
    label +
    '" style="' +
    STYLE_TEXTBOX +
    '">' +
    esc(text) +
    "</textarea>"
  );
}

/* ---- v69：ラウンドの振り返り ----
 * 今のラウンドと、履歴の1回分の両方で使う。計算に使うのは、ホールごとの内訳（record.js の roundRows と同じ形）だけ
 */

/** ホールの打数を、計画（マイパー・上限）と比べた印。計画の無いコースは "" 。"my" マイパー以内／"lim" 上限以内／"over" 上限超え */
function holeMark(co, n, s) {
  const d = co && co.holes[n - 1];
  if (!d || !co.mypar || s == null) return "";
  return s <= d.p + co.mypar ? "my" : s <= (d.goal || d.p + 2) ? "lim" : "over";
}

const MARK_TEXT = { my: "◎", lim: "○", over: "▲" };
const MARK_COLOR = { my: "var(--good)", lim: "var(--fg)", over: "var(--danger)" };

/** ±の付いた数（0 は ±0） */
function signN(n) {
  return n > 0 ? "+" + n : n < 0 ? "−" + -n : "±0";
}

/** 振り返りの数字。rows：ホールごとの内訳、co：コース（分からなければ null） */
function reviewOf(rows, co, live) {
  const sum = (f) => rows.reduce((a, r) => a + (f(r) || 0), 0),
    put = rows.filter((r) => r.pt != null && r.pt > 0),
    three = put.filter((r) => r.pt >= 3),
    marks = { my: [], lim: [], over: [] };
  rows.forEach((r) => {
    const m = holeMark(co, r.n, r.s);
    if (m) marks[m].push(r.n);
  });
  const t = sum((r) => r.s),
    par = sum((r) => r.p),
    done = {};
  // 途中のホール（まだカップに入っていない）は、見こみの計算では「残り」に数える
  const fin = rows.filter((r) => !(live && unfinished(r.n))),
    base = fin.reduce((a, r) => a + r.s, 0);
  fin.forEach((r) => (done[r.n] = 1));
  const rest = co ? co.holes.map((d, i) => ({ d, n: i + 1 })).filter((x) => !done[x.n]) : [];
  return {
    n: rows.length,
    t,
    par,
    putts: sum((r) => r.pt),
    putHoles: put.length,
    three: three.map((r) => r.n),
    extra: three.reduce((a, r) => a + r.pt - 2, 0), // 2パットを超えた分
    ob: sum((r) => r.ob),
    obHoles: rows.filter((r) => r.ob).map((r) => r.n),
    bunker: sum((r) => r.bk),
    miss: sum((r) => r.ms),
    marks,
    byPar: [3, 4, 5]
      .map((p) => {
        const v = rows.filter((r) => r.p === p);
        return v.length ? { p, n: v.length, avg: v.reduce((a, r) => a + r.s, 0) / v.length } : null;
      })
      .filter(Boolean),
    rest: rest.length,
    restBogey: base + rest.reduce((a, x) => a + x.d.p + 1, 0), // 残りを全部ボギーなら
    restDouble: base + rest.reduce((a, x) => a + x.d.p + 2, 0), // 残りを全部ダブルボギーなら
  };
}

/** 振り返りの中身（live：ラウンドの途中の見こみも出す） */
function reviewHtml(rows, co, live) {
  if (!rows.length) return "";
  const v = reviewOf(rows, co, live),
    H_ = (a) => a.join("・") + "番",
    li = (t) => '<p class="note" style="color:var(--fg)">・' + t + "</p>";
  let o = "";
  if (live && v.rest)
    o +=
      '<p style="margin:0;font-weight:700" id="pace">残り' +
      v.rest +
      "ホールを全部ボギーなら " +
      v.restBogey +
      "、ダブルボギーなら " +
      v.restDouble +
      "</p>";
  o += li(
    v.n + "ホールで " + v.t + "打（パーより " + signN(v.t - v.par) + "）。" +
      v.byPar.map((x) => "パー" + x.p + "の平均 " + x.avg.toFixed(1)).join("、"),
  );
  if (co && co.mypar)
    o += li(
      '<b style="color:var(--good)">◎ マイパー以内 ' + v.marks.my.length + "</b>、○ 上限以内 " + v.marks.lim.length +
        '、<b style="color:var(--danger)">▲ 上限超え ' + v.marks.over.length + "</b>" +
        (v.marks.over.length ? "（" + H_(v.marks.over) + "）" : ""),
    );
  if (v.putHoles)
    o += li(
      "パット " + v.putts + "（1ホール平均 " + (v.putts / v.putHoles).toFixed(1) + "）。" +
        (v.three.length
          ? "3パット以上 " + v.three.length + "ホール（" + H_(v.three) + "）。全部2パットなら " + v.extra + "打少ない"
          : "3パット以上はありません"),
    );
  o += li(
    v.ob
      ? "OB・池・ロスト・前進 " + v.ob + "回（" + H_(v.obHoles) + "）。1回で、およそ2打（打ち直しと1打罰）"
      : "OB・池・ロストはありません",
  );
  if (v.bunker || v.miss) o += li("バンカーから " + v.bunker + "打、空振り " + v.miss + "回");
  return o;
}

/** 今のラウンドの振り返りの枠 */
function reviewCard() {
  const rows = roundRows();
  return rows.length ? card("ラウンドの振り返り", reviewHtml(rows, CO, true), ' id="review"') : "";
}

/** 履歴の1回分の、ホールごとの内訳（日付を押すと開く） */
function histDetail(x) {
  const r = histRound(x),
    co = courseList().find((c) => c.name === r.course) || null;
  if (!r.rows.length) return '<p class="note">この回は、ホールごとの打数が残っていません（合計だけの記録です）。</p>';
  return (
    '<div class="h">' + esc(x.date) + " " + esc(r.course) + "（" + r.t + "打）</div>" +
    reviewHtml(r.rows, co, false) +
    '<div style="overflow-x:auto"><table style="font-size:14px"><thead><tr><th>H</th><th>Par</th><th>打数</th><th>差</th><th>パット</th><th>OB</th></tr></thead><tbody>' +
    r.rows
      .map((h) => {
        const m = holeMark(co, h.n, h.s);
        return tableRow([
          h.n,
          h.p,
          m ? '<b style="color:' + MARK_COLOR[m] + '">' + h.s + " " + MARK_TEXT[m] + "</b>" : h.s,
          signN(h.s - h.p),
          h.pt == null ? "-" : h.pt,
          h.ob || "-",
        ]);
      })
      .join("") +
    "</tbody></table></div>" +
    '<button class="ghost" data-hcopy="' + esc(x.id) + '">この回の結果をコピー</button>'
  );
}

/** 「スコア」画面を描く */
function scoreView() {
  // a番〜b番の行と、その合計を作る
  const half = (a, b) => {
    let t = 0,
      html = "";
    for (let i = a; i <= b; i++) {
      const h = R.holes[i],
        s = stat(h),
        v = h && touched(h) ? strokes(h) : null;
      if (v != null) t += v;
      html += tableRow(
        [
          i,
          D[i - 1].p,
          v == null
            ? "-"
            : ((m) => (m ? '<b style="color:' + MARK_COLOR[m] + '">' + v + " " + MARK_TEXT[m] + "</b>" : v))(
                holeMark(CO, i, v), // v69：計画のあるコースは、マイパー・上限と比べた印
              ),
          h && h.putts ? h.putts : "-",
          s.bunker || "-",
          s.miss || "-",
          s.ob || "-",
        ],
        ' data-hole="' + i + '"',
      );
    }
    return { html, t };
  };
  const sum = (name, t) =>
    '<tr class="sum"><td colspan="2">' +
    name +
    "</td><td>" +
    t +
    "</td><td></td><td></td><td></td><td></td></tr>";
  const o = half(1, 9),
    i = half(10, 18);
  app.innerHTML =
    '<section class="card"><div class="h">合計 ' +
    (o.t + i.t) +
    " 打</div><table><thead><tr><th>H</th><th>Par</th><th>打数</th><th>パット</th><th>B</th><th>空</th><th>OB</th></tr></thead><tbody>" +
    o.html +
    sum("OUT", o.t) +
    i.html +
    sum("IN", i.t) +
    '</tbody></table><p class="note">Bはバンカーの打数、空は空振りです。行をタップするとそのホールを開きます。' +
    (CO.mypar ? "◎はマイパー以内、○は上限以内、▲は上限超えです。" : "") +
    "</p></section>" +
    reviewCard() +
    exportBox() +
    feelStats() +
    histBox();
}

/** 結果を送る欄（コピー・共有） */
function exportBox() {
  return (
    '<section class="card"><div class="h">結果を送る</div>' +
    twoButtons(
      '<button class="act" data-rcopy="1">結果をコピー</button>',
      '<button class="ghost" data-rshare="1">結果を共有</button>',
    ) +
    note("ホールごとの打数・パットと、全ショットの記録をまとめます。スクリーンショットは不要です。") +
    (U.rtext ? textBox("rtext", resultText(), "結果") : "") +
    "</section>"
  );
}

/** 番手を、「番手の距離」に並んでいる順にする */
function clubOrder(names) {
  const order = R.clubs.map((c) => c.name);
  return names.slice().sort((a, b) => order.indexOf(a) - order.indexOf(b));
}

/** 並びの中に出てくる番手の名前（重なりなし） */
function clubNames(shots) {
  const names = [];
  shots.forEach((s) => {
    if (names.indexOf(s.c) < 0) names.push(s.c);
  });
  return clubOrder(names);
}

/** 番手別の傾向（方向・当たり）と、実測飛距離、研究用コピー */
function feelStats() {
  const L = allShots();
  if (!L.length) return "";
  const n = (l, f) => l.filter(f).length || "-";
  const rows = clubNames(L)
    .map((c) => {
      const l = L.filter((s) => s.c === c);
      return tableRow([
        "<b>" + esc(c) + "</b>",
        l.length,
        n(l, (s) => s.dir === "left"),
        n(l, (s) => s.dir === "straight"),
        n(l, (s) => s.dir === "right"),
        n(l, (s) => s.hit === "good"),
        n(l, (s) => s.hit === "fat"),
        n(l, (s) => s.hit === "top"),
        n(l, (s) => s.hit === "shank"),
      ]);
    })
    .join("");
  return (
    '<section class="card"><div class="h">番手別の傾向</div><div style="overflow-x:auto"><table style="font-size:14px">' +
    "<thead><tr><th>番手</th><th>球</th><th>左</th><th>直</th><th>右</th><th>芯</th><th>ダ</th><th>ト</th><th>シ</th></tr></thead><tbody>" +
    rows +
    '</tbody></table></div><p class="note">直はまっすぐ、ダはダフリ、トはトップ、シはシャンクです。履歴に保存した分も含みます。</p>' +
    distStats() +
    '<button class="ghost" data-csv="1">研究用に記録をコピー</button>' +
    (U.csv
      ? textBox("csvbox", shotCsv(), "記録データ") +
        '<p class="note">表計算に貼り付けられます。このチャットに貼れば分析もできます。</p>'
      : "") +
    "</section>"
  );
}

/** 番手別の実測飛距離（GPS） */
function distStats() {
  const L = allShots().filter((s) => s.dist);
  if (!L.length)
    return '<p class="note">実測はまだありません。GPSをオンにして、球に着いたら球の場所を押すと記録します。</p>';
  const props = distProposals().length;
  return (
    '<div class="h">番手別の実測飛距離（GPS）</div><div style="overflow-x:auto"><table style="font-size:14px"><thead><tr><th>番手</th><th>回数</th><th>中央</th><th>平均</th><th>最長</th><th>最短</th></tr></thead><tbody>' +
    // v44：振りの大きさごとに分ける（前の版の sw の無い打はスリークォーター扱い）
    clubNames(L)
      .flatMap((c) =>
        Object.keys(SWING)
          .filter((w) => L.some((s) => s.c === c && (s.sw || "f") === w))
          .map((w) => [c, w]),
      )
      .map(([c, w]) => {
        const v = L.filter((s) => s.c === c && (s.sw || "f") === w).map((s) => s.dist);
        return tableRow([
          "<b>" + esc(c) + '</b><br><small style="white-space:nowrap">' + SWING[w] + "</small>",
          v.length,
          Math.round(median(v)) + "Y",
          Math.round(v.reduce((a, b) => a + b, 0) / v.length) + "Y",
          Math.max(...v) + "Y",
          Math.min(...v) + "Y",
        ]);
      })
      .join("") +
    "</tbody></table></div>" +
    note(
      "転がりを含む、止まった場所までの直線距離です。振りの大きさ（スリークォーター・ハーフ・腰高）ごとに分けています。" +
        "中央は、小さい順に並べた真ん中の値（1回の大きなミスに引っぱられにくい）。" +
        "GPSの誤差で10Y前後ずれることがあります。",
    ) +
    (props
      ? '<p class="note" id="prophint" style="color:var(--fg)">番手の距離の見直し案が' +
        props +
        "件あります。「番手の距離」の画面で確認できます。</p>"
      : "")
  );
}

/** ラウンド履歴（保存・コース別の表示・平均・削除・整理） */
function histBox() {
  const all = R.hist || [],
    m = roundSummary(),
    saved = R.rid && all.some((x) => x.id === R.rid),
    names = [];
  all.forEach((x) => {
    if (names.indexOf(histCourse(x)) < 0) names.push(histCourse(x));
  });
  const pick = names.indexOf(U.hcourse) >= 0 ? U.hcourse : "", // 選んでいるコース（""＝すべて）
    L = pick ? all.filter((x) => histCourse(x) === pick) : all,
    full = L.filter((x) => x.n === 18), // 平均とベストは18ホール回ったラウンドだけ
    avg = (k) => (full.length ? (full.reduce((a, x) => a + k(x), 0) / full.length).toFixed(1) : "-"),
    big = (label, v) =>
      "<div><small>" + label + '</small><div style="font-weight:700;font-size:20px">' + v + "</div></div>";
  const rows = L.map((x) =>
    tableRow([
      // v69：押すと、ホールごとの内訳を開く
      '<button class="ghost" style="width:100%;min-height:44px;padding:2px 4px;font-size:14px;line-height:1.25" data-hopen="' +
        esc(x.id) +
        '" aria-expanded="' +
        (U.hopen === x.id) +
        '"><span style="white-space:nowrap">' +
        esc(x.date.slice(5)) +
        (U.hopen === x.id ? " ▲" : " ▼") +
        "</span><br><small>" +
        esc(histCourse(x).slice(0, 6)) +
        "</small></button>",
      x.t + (x.n < 18 ? "<small>（" + x.n + "H）</small>" : ""),
      x.a.putts,
      x.a.bunker,
      x.a.miss,
      x.a.ob,
      '<button class="ghost" style="min-height:44px;min-width:40px;padding:0 6px;font-size:14px" aria-label="この回を消す" data-hdel="' +
        esc(x.id) +
        '">' +
        (U.hdel === x.id ? "消す" : "×") +
        "</button>",
    ]) +
    (U.hopen === x.id
      ? '<tr id="hdetail"><td colspan="7" style="text-align:left;background:var(--bg)"><div style="display:grid;gap:6px">' +
        histDetail(x) +
        "</div></td></tr>"
      : ""),
  ).join("");
  const slim = slimCount();
  return (
    '<section class="card"><div class="h">ラウンド履歴</div><button class="act" data-hsave="1"' +
    (m.n ? "" : " disabled") +
    ">" +
    (saved ? "このラウンドの履歴を更新" : "このラウンドを履歴に保存") +
    "</button>" +
    (all.length
      ? (names.length > 1
          ? '<select id="hsel" class="input" aria-label="履歴に出すコース" style="width:100%;font-size:16px">' +
            optionTag("", "すべてのコース（" + all.length + "回）", !pick) +
            names
              .map((c) =>
                optionTag(c, c + "（" + all.filter((x) => histCourse(x) === c).length + "回）", c === pick),
              )
              .join("") +
            "</select>"
          : "") +
        '<div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;text-align:center">' +
        big(
          "平均スコア",
          avg((x) => x.t),
        ) +
        big("ベスト", full.length ? Math.min(...full.map((x) => x.t)) : "-") +
        big(
          "平均パット",
          avg((x) => x.a.putts),
        ) +
        "</div><div style=\"overflow-x:auto\"><table><thead><tr><th>日付</th><th>打数</th><th>パ</th><th>B</th><th>空</th><th>OB</th><th></th></tr></thead><tbody>" +
        rows +
        '</tbody></table></div><p class="note">日付を押すと、ホールごとの内訳と振り返りが出ます。平均とベストは18ホール記録したラウンドだけで計算します。' +
        (names.length > 1 && !pick
          ? "パーのちがうコースが混ざるので、コースを選ぶと比べやすくなります。"
          : "") +
        "</p>"
      : '<p class="note">保存すると次回以降も残り、平均スコアやパット数を見られます。</p>') +
    (m.n
      ? '<button class="ghost" data-hnew="1">' +
        (U.hnew ? "もう一度押すと、今の記録を履歴に保存してから新しく始めます" : "新しいラウンドを始める") +
        "</button>"
      : "") +
    (R.hdelLast && R.hdelLast.e
      ? '<button class="ghost" data-hundo="1" style="width:100%">消した履歴（' +
        esc(R.hdelLast.e.date) +
        "・" +
        esc(histCourse(R.hdelLast.e)) +
        "）を元に戻す</button>"
      : "") +
    bkWarn() +
    '<p class="note" id="usage">この端末に保存している量：約' +
    Math.max(1, Math.round(storeBytes() / 1024)) +
    "KB（前の版から引き継いだ分の写しを含む。上限の目安は約5,000KB）。控え：" +
    (R.bkAt ? esc(R.bkAt) + "に取りました" : "まだ取っていません") +
    "（「番手の距離」の画面の「記録の控え」）。</p>" +
    (slim
      ? '<button class="link" data-hslim="1">' +
        (U.hslim
          ? "もう一度押すと、1年より前の" + slim + "回分の1打ごとの記録を消します（打数は残ります）"
          : "1年より前の履歴を軽くする（1打ごとの記録だけ消す）") +
        "</button>"
      : "") +
    "</section>"
  );
}
