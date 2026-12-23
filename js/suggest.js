/*
 * 番手の提案（残り距離と球の場所から、次に持つ番手を決める）
 */

/** 番手を、距離の短い順に並べる（選んでいるスイングの距離で） */
function byDist() {
  const o = (c) => R.clubs.indexOf(c);
  return R.clubs
    .filter((c) => c.dist > 0)
    .slice()
    .sort((a, b) => cd(a) - cd(b) || o(b) - o(a));
}

/**
 * 勧めの文（「7I」「5W/5U」「5U／7I（9I以下は不可）」など）の中の番手。
 * v75：かっこの中は注意書きなので見ない（前は、不可の 9I にもお勧めの印が付いていた）
 */
function recClubs(rec) {
  const t = rec ? String(rec).replace(/（[^）]*）/g, "") : "";
  return R.clubs.filter((c) => t.indexOf(c.name) >= 0);
}

/** 球の場所（未設定ならFW） */
function lieOf(h) {
  return h.lie || "fw";
}

/** その球の場所で「使わない」番手か */
function ng(c, h) {
  const k = lieOf(h);
  if (k === "light") return /1W|3W|5W|6I/.test(c.name);
  if (k === "deep") return !/AW|SW/.test(c.name);
  if (k === "bunker") return c.name !== "SW";
  return false;
}

/** 球の場所を考えた目安の距離（浅いラフは1割引、深いラフとバンカーは半分）。sw を渡すとその振り、無ければ選んでいるスイングの距離 */
function eff(c, h, sw) {
  const k = lieOf(h),
    y = swDist(c, sw || R.swing),
    f = k === "light" ? 0.9 : k === "deep" || k === "bunker" ? 0.5 : 1;
  return f === 1 ? y : Math.round((y * f) / 5) * 5;
}

/** v67：番手を選ぶときの距離（「キャリーで選ぶ」ならキャリー、ふだんは合計）。浅いラフは1割引 */
function pickDist(c, h) {
  const k = lieOf(h),
    f = k === "light" ? 0.9 : 1;
  return R.pick === "c" ? Math.round((cy(c) * f) / 5) * 5 : eff(c, h);
}

/** v67：提案に距離（合計・キャリー）と、転がりが要るときの知らせを付ける */
function withCarry(s, c, h, r) {
  if (!c) return s;
  const k = lieOf(h),
    f = k === "light" ? 0.9 : 1;
  s.y = eff(c, h);
  s.cy = Math.round((cy(c) * f) / 5) * 5;
  s.n += longNote(c);
  if (r == null || R.pick === "c") return s;
  const need = r - s.cy;
  if (need >= CARRY_NEED && s.y >= r) {
    const alt = byDist().find(
      (x) => !/1W|3W/.test(x.name) && !ng(x, h) && Math.round((sureCarry(x) * f) / 5) * 5 >= r,
    );
    s.w =
      "キャリーは約" +
      s.cy +
      "Yで、約" +
      need +
      "Y転がって届く計算です。転がらないとき（上り・濡れた芝・手前にバンカーや池）は" +
      (alt
        ? "、" + alt.name + "（キャリー約" + Math.round((sureCarry(alt) * f) / 5) * 5 + "Y）。"
        : "、キャリーで届く番手はありません。手前から寄せる考えで。");
  }
  return s;
}

/** 長い残り距離を、どの番手で何回に分けて運ぶかの計画 */
function planFw(r, l) {
  const a = l.filter((c) => !/1W|3W/.test(c.name));
  if (!a.length) return null;
  const seqOf = (u) => {
    const q = [];
    let x = r;
    while (x > 30 && q.length < 5) {
      const f = a.find((c) => cd(c) >= x && cd(c) <= cd(u));
      if (f) {
        q.push(f.name);
        x = 0;
        break;
      }
      q.push(u.name);
      x -= cd(u);
    }
    if (x > 0) q.push("寄せ");
    return q;
  };
  let best = null;
  ["7I", "5U"]
    .map((nm) => a.find((c) => c.name === nm))
    .filter(Boolean)
    .concat([a[Math.max(0, a.length - 3)]])
    .forEach((u) => {
      const q = seqOf(u);
      if (!best || q.length < best.q.length) best = { u, q };
    });
  return best;
}

/** n番で次に持つ番手の提案（ティーでは狙いと池越えの注意を添える） */
function suggest(n) {
  const s = suggest0(n),
    d = D[n - 1];
  if (!H(n).green && atTee(n)) {
    if (d.aim && s.n.indexOf(d.aim) < 0) s.n = d.aim + (s.n ? "　" + s.n : "");
    if (d.plus) s.n += " 池越えのため、" + d.plus + "Y足して選んでいます。";
    const w = teeShort(n, d, s);
    if (w) s.w = w;
  }
  return s;
}

/**
 * v76：確かめのための距離（合計）。設定の距離と、練習の記録（5球以上）の真ん中の、短いほう。
 * 設定が実際より長い番手を「越える」「届く」と言わないため（例：6I ハーフは設定155Y・記録126Y）
 */
function sureDist(c) {
  const g = recDist(c.name, R.swing);
  return g && g.n >= GAP_N ? Math.min(cd(c), g.med) : cd(c);
}

/** v76：確かめのためのキャリー（sureDist に、キャリーの割合を掛ける） */
function sureCarry(c) {
  return Math.min(cy(c), Math.round((sureDist(c) * carryRatio(c.name, R.swing).r) / 5) * 5);
}

/** v76：勧めの番手の設定が、練習の記録より10Y以上長いときの一言（設定は変えない。本人が決めるまでの注意） */
function longNote(c) {
  const g = distGaps().find((x) => x.name === c.name && x.sw === R.swing && x.now > x.y);
  return g ? " ※" + c.name + "の" + SWING[R.swing] + "は、練習の記録では約" + g.y + "Yです（" + g.n + "球の真ん中）。" : "";
}

/**
 * v76：ティーの勧めの番手が、今の振りで足りるかを確かめる（攻略の文は、番手の距離を測り直す前に書いたため）。
 *   池・谷越え（over）：キャリーが「要る距離＋10Y」（目測なので余裕を見る）に足りなければ知らせる。
 *                       はじめから刻む番手（要る距離の6割未満）は見ない
 *   パー3：合計が、グリーン中央まで10Y以上足りなければ知らせる（「届かなくてよい」ホールは除く）
 */
function teeShort(n, d, s) {
  const l = recClubs(s.rec),
    sw = SWING[R.swing],
    names = (a) => a.map((c) => c.name).join("・"),
    far = byDist().filter((c) => !/1W|3W/.test(c.name));
  if (d.over && R.tee === CO.base) {
    const need = d.over + 10,
      bad = l.filter((c) => sureCarry(c) < need && sureCarry(c) >= d.over * 0.6);
    if (!bad.length) return "";
    const ok = far.find((c) => sureCarry(c) >= need);
    return (
      "越えるのにキャリー約" + d.over + "Yが要ります。" +
      bad.map((c) => c.name + "の" + sw + "はキャリー約" + sureCarry(c) + "Y").join("、") +
      "で、" + (bad.some((c) => sureCarry(c) < d.over) ? "足りません。" : "余裕がありません。") +
      (ok ? ok.name + "（キャリー約" + sureCarry(ok) + "Y）なら越える計算です。" : "この振りで越える番手はありません。振りを大きくするか、手前に刻みます。")
    );
  }
  const r = rem(n);
  if (d.p !== 3 || !l.length || /届かなくてよい/.test(d.aim || "") || l.some((c) => sureDist(c) > r - 10)) return "";
  const ok = far.find((c) => sureDist(c) >= r);
  return (
    names(l) + "の" + sw + "は約" + Math.round(Math.max(...l.map((c) => sureDist(c))) / 5) * 5 + "Yで、グリーン中央まで届きません。" +
    (ok ? "届かせるなら " + ok.name + "（約" + Math.round(sureDist(ok) / 5) * 5 + "Y）。" : "")
  );
}

/** 提案の本体。{c: 大きく出す番手, n: 説明, rec: 番手ボタンに印を付ける番手} */
function suggest0(n) {
  const s = suggest1(n),
    h = H(n),
    d = D[n - 1],
    r = rem(n), // v76：池越えの余裕（plus）は番手を選ぶときだけに使い、転がりの知らせは本当の残りで計算する
    c = s.dc ? R.clubs.find((x) => x.name === s.dc) : null;
  // v67：番手が1本に決まった提案に、合計とキャリーを付ける（ティーの 1W・決まった番手は、転がりの知らせなし）
  return c ? withCarry(s, c, h, s.tee ? null : r) : s;
}

/** 提案の本体（v67 までの suggest0）。dc＝距離を出す番手、tee＝ティーの決まった番手 */
function suggest1(n) {
  const h = H(n),
    d = D[n - 1],
    r = rem(n) + (d.plus && !h.green && atTee(n) ? d.plus : 0);
  if (h.green) return { c: "パター", n: "カップをオーバーしない強さで。", rec: null };
  if (atTee(n) && d.club && !(R.tee !== CO.base && d.p === 3))
    return {
      c: d.club,
      n: (d.aim || "") + (R.tee === CO.base ? "" : " ※攻略文は" + TN[CO.base] + "基準です。"),
      rec: d.club,
      dc: d.club,
      tee: true,
    };
  if (atTee(n) && !d.club && d.p >= 4 && R.clubs.some((c) => c.name === "1W"))
    return { c: "1W", n: d.aim ? "" : "フェアウェイの広いほうへ。曲げないことを優先します。", rec: "1W", dc: "1W", tee: true };
  const l = byDist();
  if (!l.length) return { c: "番手を登録", n: "「番手の距離」で登録してください。", rec: null };
  const k = lieOf(h);
  if (k === "bunker") return { c: "SWで出す", n: "距離より、1回で出すことを優先します。", rec: "SW" };
  if (k === "deep")
    return { c: "SWかAWで出す", n: "距離は考えません。フェアウェイへ戻せれば成功です。", rec: "SW" };
  if (r <= 30) return { c: "SWかAWで寄せる", n: "グリーン中央へ。ピンは狙いません。", rec: "SW" };
  if (k === "light") {
    const a = l.filter((c) => !ng(c, h)),
      fit = a.find((c) => pickDist(c, h) >= r);
    if (fit)
      return {
        c: fit.name,
        n: "ラフのため目安" + eff(fit, h) + "Y。短く持って、コンパクトに振ります。",
        rec: fit.name,
        dc: fit.name,
      };
    const u = a.find((c) => c.name === "7I") || a[a.length - 1];
    return {
      c: "7Iか8Iで花道へ",
      n:
        "ラフから無理に届かせません。7Iは目安" + eff(u, h) + "Yで残り約" + Math.max(0, r - eff(u, h)) + "Y。",
      rec: "7I",
    };
  }
  const fit = l.find((c) => pickDist(c, h) >= r && !/1W|3W/.test(c.name));
  if (fit)
    return {
      c: fit.name,
      n: "目安" + cd(fit) + "Y。池とバンカーを避ける番手を優先します。",
      rec: fit.name,
      dc: fit.name,
    };
  if (d.p === 3 && atTee(n)) {
    const u3 = l.filter((c) => c.name !== "1W").pop();
    if (u3)
      return {
        c: u3.name,
        n: "届く番手がありません。いちばん飛ぶ番手で、危険の少ない側を狙います。",
        rec: u3.name,
        dc: u3.name,
      };
  }
  const pl = planFw(r, l),
    u = pl ? pl.u : l.find((c) => c.name === "5U") || l[Math.max(0, l.length - 3)];
  // v72：「キャリーで選ぶ」で、合計なら届くがキャリーでは届かないとき。「1回でグリーンへ」と言い切らない
  if (R.pick === "c" && cd(u) >= r)
    return {
      c: u.name,
      n:
        "キャリーで届く番手はありません。" +
        u.name +
        "はキャリー約" +
        cy(u) +
        "Yで、あと約" +
        Math.max(0, r - cy(u)) +
        "Yは転がりが要ります。手前にバンカーや池があるときは、無理をせず手前へ。",
      rec: u.name,
      dc: u.name,
    };
  return {
    c: u.name + "で運ぶ",
    n:
      (pl ? "計画：" + pl.q.join(" → ") + "（" + pl.q.length + "回でグリーンへ）。" : "") +
      "目安" +
      cd(u) +
      "Yで残り約" +
      Math.max(0, r - cd(u)) +
      "Y。曲げないことを優先します。",
    rec: u.name,
    dc: u.name,
    tee: true, // 運ぶ打は転がりの知らせを出さない（グリーンまで届かせる打ではないため）
  };
}

/** 残り距離ごとの番手の表（アドバイス画面用） */
function bands(k) {
  const h0 = { lie: k },
    a = byDist().filter((c) => !/1W|3W/.test(c.name) && !ng(c, h0));
  let p = 0;
  const o = [];
  a.forEach((c) => {
    const d = eff(c, h0);
    if (d > p) {
      o.push([p ? p + 1 + "〜" + d + "Y" : d + "Y以内", c.name]);
      p = d;
    }
  });
  o.push([p + 1 + "Y以上", k === "light" ? "7Iか8Iで花道へ" : "5Uで刻む"]);
  return o;
}

/** 球の場所ごとの一言 */
function lieTip(n, h) {
  if (R.simple || h.green || atTee(n)) return "";
  return LIE_TIPS[lieOf(h)];
}

/* ---- 番手の距離の見直し ---- */

/**
 * 実測（GPS）から、番手の距離の見直し案を作る。
 * 対象は「FWから、スリークォーターで打って、結果が普通」の打だけ（ラフやミス、小さい振りの距離で計画を短くしすぎないため）。
 * 3回以上の実測があり、中央値を5Y単位に丸めた値が今の設定と10Y以上ちがう番手だけを出す。
 * 戻り値: [{ name: 番手, n: 回数, med: 中央値, min, max, from: 今の設定, to: 見直し案 }]
 */
function distProposals() {
  // v44：ハーフ・腰高の打は除く（設定の距離はスリークォーターなので。sw の無い前の版の打は、当時の勧めどおりスリークォーター扱い）
  const L = allShots().filter(
    (s) => s.dist && s.r === "ok" && (s.lie || "fw") === "fw" && (s.sw || "f") === "f",
  );
  return R.clubs
    .map((c) => {
      const v = L.filter((s) => s.c === c.name)
        .map((s) => s.dist)
        .sort((a, b) => a - b);
      if (v.length < 3) return null;
      const med = Math.round(median(v)),
        to = Math.round(med / 5) * 5;
      if (Math.abs(to - c.dist) < 10) return null;
      return { name: c.name, n: v.length, med, min: v[0], max: v[v.length - 1], from: c.dist, to };
    })
    .filter(Boolean);
}
