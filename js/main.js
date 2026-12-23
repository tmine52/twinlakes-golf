/*
 * 画面の描き直し、ボタンの処理、起動
 *
 * ボタンには data-◯◯ という目印を付けてある（例：<button data-club="7I">）。
 * 押されたら、下の ON_CLICK から同じ名前の処理を探して動かす。
 */

/* ---- 画面の描き直し ---- */

const VIEWS = { hole: holeView, score: scoreView, advice: adviceView, clubs: clubsView, coach: coachView };

const QUICK_MS = 1000; // 二度押しとみなす時間（ミリ秒）

/** 今の画面を描き直す */
function render() {
  // お試しモード：ホールやコースが変わったら、立つ場所をそのホールのティーに置き直す
  if (DEMO && R.gps && SIM.n !== R.cur + "/" + CO.id) simSet(null);
  // v79：キーボードや読み上げで操作しているとき、描き直しても同じボタンに焦点を残す
  const f = document.activeElement,
    key = f && f.tagName === "BUTTON" && app.contains(f) ? JSON.stringify(f.dataset) : null;
  VIEWS[U.view]();
  // v73：ラウンドの途中は、コースの選択をいちばん下に置く（毎打使うものを上に寄せるため）
  if (U.view === "hole") app.insertAdjacentHTML(roundSummary().n ? "beforeend" : "afterbegin", courseBar());
  if (DEMO) app.insertAdjacentHTML("afterbegin", demoBar());
  app.insertAdjacentHTML("beforeend", verLine());
  if (SAVE_BAD) app.insertAdjacentHTML("afterbegin", saveBadBox());
  scoreBar();
  document
    .querySelectorAll(".tabbar button")
    .forEach((b) => b.setAttribute("aria-current", b.dataset.view === U.view));
  if (key && key !== "{}") {
    const b = [...app.querySelectorAll("button")].find((x) => JSON.stringify(x.dataset) === key);
    if (b) b.focus({ preventScroll: true });
  }
}

/** v78：保存に失敗している間、画面の上に出し続ける知らせ（前は4秒で消え、気づかずに続けると記録が全部消えた） */
function saveBadBox() {
  return (
    '<section class="card" id="savebad" style="border:2px solid var(--danger)"><p style="margin:0;font-weight:700;color:var(--danger)">記録を保存できていません</p>' +
    '<p class="note">このままアプリを閉じると、今日の記録が消えます。端末の空き容量が足りないか、プライベートモードで開いている可能性があります。先に控えをコピーして、メモなどに貼り付けてください。</p>' +
    '<button class="act" data-bk="copy">控えをコピー</button></section>'
  );
}

/** v78：ほかの画面で記録が変わったら、この画面も新しくする */
function syncNow() {
  try {
    if (!syncOther()) return;
    const e = document.activeElement;
    if (!(e && /^(INPUT|TEXTAREA)$/.test(e.tagName) && e.value !== "" && !e.readOnly)) render(); // 入力中は描き直さない
    say("ほかの画面で入れた記録を読み直しました。", 4000);
  } catch (er) {}
}
addEventListener("storage", (e) => e.key === SK && syncNow());
addEventListener("pageshow", () => syncNow());
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  syncNow();
  gpsWake(); // v79
});

/** 全画面のいちばん下に出す、アプリの名前・版・日付 */
function verLine() {
  return (
    '<p class="note" id="verline" style="text-align:center">' +
    esc(APP_NAME + " " + APP_VER + "（" + APP_DATE + "）" + (DEMO ? "・お試しモード中" : "")) +
    "</p>"
  );
}

/** 画面の上に付く帯（合計打数と今のホールの打数。押すとスコア画面） */
function scoreBar() {
  let b = document.getElementById("scorebar");
  if (!b) {
    b = document.createElement("button");
    b.id = "scorebar";
    b.dataset.view = "score";
    b.setAttribute("aria-label", "スコアを開く");
    b.style.cssText =
      "position:sticky;top:0;z-index:6;display:block;width:100%;max-width:640px;margin:8px auto;padding:6px 12px;text-align:left;background:var(--surface);color:var(--fg);border:1px solid var(--line);border-radius:6px;font:inherit;box-shadow:0 2px 6px rgba(0,0,0,.08)";
    app.parentNode.insertBefore(b, app);
  }
  let total = 0,
    otherPar = 0, // 今のホール以外の、パーの合計
    otherStrokes = 0; // 今のホール以外の、打数の合計
  const a = { bunker: 0, miss: 0, ob: 0, putts: 0 };
  D.forEach((d, i) => {
    const h = R.holes[i + 1];
    if (!h || !touched(h)) return;
    total += strokes(h);
    if (i + 1 !== R.cur) {
      otherPar += d.p;
      otherStrokes += strokes(h);
    }
    const s = stat(h);
    Object.keys(a).forEach((k) => (a[k] += s[k]));
  });
  const over = otherStrokes - otherPar;
  b.innerHTML =
    '<div style="display:flex;justify-content:space-between;gap:8px;font-weight:700;font-size:16px"><span>合計 ' +
    total +
    "打" +
    (otherPar ? "（他ホール " + (over > 0 ? "+" : "") + over + "）" : "") +
    "</span><span>" +
    R.cur +
    "番 " +
    strokes(H(R.cur)) +
    '打</span></div><div style="font-size:13px;color:var(--muted)">パット' +
    a.putts +
    "・バンカー" +
    a.bunker +
    "・空振り" +
    a.miss +
    "・OB池" +
    a.ob +
    '<span style="float:right">' +
    APP_VER +
    "</span></div>";
  // v71：帯の高さ（文字を大きくしていると変わる）。移動したときに、行き先が帯の裏に隠れないようにする
  document.documentElement.style.setProperty("--topbar", b.offsetHeight + "px");
}

/* ---- ボタンの処理 ---- */

/** v73：「◯で打つ」と「到着」は同じ場所に出る。二度押しで、両方が続けて効かないようにする */
function quickTwice() {
  const t = Date.now(),
    two = t - (U.quickAt || 0) < QUICK_MS;
  if (two) say("続けて押されたので、記録していません。もう一度押してください。", 3000);
  else U.quickAt = t;
  return two;
}

/**
 * v88：押して画面（ホール・タブ・グリーンの上）が切り替わった直後に、同じ場所へ続けて来たタップか。
 * 二度押しの2回目が、切り替わった先のボタンに当たって、打っていない1打が記録されるのを防ぐ
 * （「カップに入った」の場所に、次のホールの「◯で打つ」が来る）。
 * 同じ種類のボタン（▶ の連打など）と、キーボードの操作は止めない
 */
function ghostTap(e, name) {
  const l = U.lastTap;
  if (!l || !l.moved || !e.detail || l.name === name || Date.now() - l.at >= QUICK_MS) return false;
  if (Math.abs(e.clientX - l.x) > 24 || Math.abs(e.clientY - l.y) > 24) return false;
  say("続けて押されたので、2回目は受け付けていません。", 2500);
  return true;
}

/** v68：番手の距離を入れ直したとき、その番手のキャリーと仮の値の表示だけを新しくする（画面は作り直さない＝入力の続きができる） */
function refreshDist(i) {
  const c = R.clubs[i],
    row = document.querySelectorAll(".cyrow")[i];
  if (!c || !row) return;
  ["f", "h", "w"].forEach((sw, k) => (row.children[k + 1].textContent = "キャリー約" + carryOf(c, sw)));
  R.clubs.forEach((x, j) => {
    const h = document.querySelector('[data-half="' + j + '"]'),
      w = document.querySelector('[data-waist="' + j + '"]');
    if (h) h.placeholder = distHint(halfOf(x), "（仮）");
    if (w) w.placeholder = distHint(waistOf(x), waistMark(x));
    const r = document.querySelectorAll(".cyrow")[j]; // 腰高の推定は、隣の番手の距離でも変わる
    if (r) r.children[3].textContent = "キャリー約" + carryOf(x, "w");
  });
}

/** 今の1打の感触（k: dir＝方向 / hit＝当たり）を付ける。同じものをもう一度押すと取り消す */
function setFeel(k, v) {
  const h = H(R.cur),
    s = h.shots[h.shots.length - 1];
  if (!s) return;
  if (s[k] === v) delete s[k];
  else s[k] = v;
  save();
  render();
}

/** data-act="◯◯" のボタンの処理（h: 今のホールの記録） */
const ACT = {
  gps() {
    R.gps = !R.gps;
    R.gps ? gpsOn() : gpsOff();
    save();
    render();
  },
  green(h) {
    arrive(h); // 最後の打の止まった場所（＝グリーン）を記録する
    h.green = true;
    U.edit = null;
    save();
    render();
    window.scrollTo(0, 0);
  },
  ungreen(h) {
    h.green = false;
    save();
    render();
  },
  fix(h) {
    const f = document.getElementById("fix"),
      v = Number(f.value);
    if (f.value === "" || !(v >= 0 && v <= 700)) {
      say("0から700までの数字を入力してください。", 3000);
      return;
    }
    h.rem = Math.round(v);
    save();
    render();
    say("残り" + Math.round(v) + "Yに直しました。", 2500);
  },
  reset() {
    if (!U.arm) {
      U.arm = true; // 1回目は確かめるだけ
      render();
      return;
    }
    U.arm = false;
    const kept = saveRound(true); // v44：履歴に残してから消す（要らなければ履歴の × で消す）
    newRound();
    save();
    render();
    say(kept ? "記録を消しました（履歴には残しています）。" : "記録を消しました。", 3000);
  },
};

/**
 * 2回押しの確認（1回目で「もう一度押すと…」と出す操作）を、全部解く。
 * 画面を移ったあとまで確認の状態が残っていると、戻ってきて1回押しただけで消えてしまうため。
 */
function disarm() {
  U.arm = U.hnew = U.hslim = U.cdel = U.bkArm = false;
  U.hdel = null;
  U.gapUndo = null;
  U.gapArm = false;
  U.edit = null; // 直している打
}

/** 押されたボタンごとの処理。名前は data-◯◯ の ◯◯。a はボタンに付けた目印の一覧 */
const ON_CLICK = {
  /* 画面の切り替え */
  view(a) {
    if (a.view === "hole" && U.view !== "hole") takeGps(); // v87：別の画面を見ているあいだの位置を入れる
    U.view = a.view;
    disarm();
    render();
    window.scrollTo(0, 0);
  },
  /** v83：よく使う言葉でさがす（もう一度押すと、もとの一覧へ） */
  lsw(a) {
    U.lsq = U.lsq === a.lsw ? "" : a.lsw;
    document.querySelector("[data-lsq]").value = U.lsq;
    lsFilter();
  },
  /** v83：ホール画面から、その場面の教えへ */
  lsgo(a) {
    U.lsq = a.lsgo;
    U.coach = "lesson";
    ON_CLICK.view({ view: "coach" });
  },
  coach(a) {
    U.coach = a.coach;
    render();
    window.scrollTo(0, 0);
  },
  /* v55：プロのアドバイス。ホール画面の「ラウンド前チェック」から開く */
  gopro() {
    U.view = "coach";
    U.coach = "pro";
    disarm();
    render();
    window.scrollTo(0, 0);
  },
  /* v59：ホール画面から「当日の準備」を開く */
  goprep() {
    U.view = "advice";
    U.adv = "prep";
    disarm();
    render();
    window.scrollTo(0, 0);
  },
  /* v59：当日の準備のチェック（c:チェックid か ph:写真の番号。もう一度押すと外れる） */
  prep(a) {
    const [k, id] = a.prep.split(":"),
      s = prepState();
    if (!(k === "c" || k === "ph")) return;
    s[k][id] = s[k][id] ? 0 : 1;
    save();
    render();
  },
  /* v55：今日「動画を見た」（もう一度押すと取り消し） */
  pseen(a) {
    const c = proDay(ymd(), a.pseen);
    c.seen = c.seen ? 0 : 1;
    save();
    render();
  },
  /* v55：今日のチェック（id:番号:値。同じ値をもう一度押すと取り消し） */
  pchk(a) {
    const [id, i, v] = a.pchk.split(":"),
      c = proDay(ymd(), id);
    c.v[+i] = c.v[+i] === +v ? null : +v;
    save();
    render();
  },
  adv(a) {
    U.adv = a.adv;
    render();
    window.scrollTo(0, 0);
  },
  mapv(a) {
    U.mapv = a.mapv;
    render();
  },
  pic(a) {
    U.pic = a.pic;
    render();
  },
  picgo(a) {
    picStep(Number(a.picgo));
  },

  /* ホールの移動 */
  go(a) {
    const dir = Number(a.go);
    // 記録が途中に見えるホールから先へ進むときは、1回だけ止めて知らせる
    if (dir > 0 && unfinished(R.cur) && U.goArm !== R.cur) {
      U.goArm = R.cur;
      say(
        R.cur +
          "番の記録が途中のようです（今 " +
          strokes(H(R.cur)) +
          "打）。合っていれば、もう一度押すと進みます。",
        6000,
      );
      return;
    }
    U.goArm = null;
    moveTo(Math.min(18, Math.max(1, R.cur + dir)));
  },
  /** v82：カップに入った → 次のホールへ。全部回り終わっていればスコアへ */
  holed(a) {
    const n = R.cur,
      m = Number(a.holed);
    // 打数が少なすぎるとき（記録の抜け）は、▶ と同じように1回だけ止める
    if (unfinished(n) && U.goArm !== n) {
      U.goArm = n;
      say(n + "番の記録が途中のようです（今 " + strokes(H(n)) + "打）。合っていれば、もう一度押すと進みます。", 6000);
      return;
    }
    U.goArm = null;
    if (m) return moveTo(m);
    saveRound(true);
    ON_CLICK.view({ view: "score" });
  },
  hole(a) {
    U.view = "hole";
    disarm();
    moveTo(Number(a.hole));
  },

  /* 1打の記録（◀ ▶ で何打目かを選ぶ → 番手 → 到着。OB・池・ロスト・空振りは結果のボタン） */
  club(a) {
    U.f4 = false;
    clubTap(a.club);
  },
  res(a) {
    U.f4 = false;
    setResult(slotOf(H(R.cur)), a.res);
  },
  rec(a) {
    // v73：勧めの番手で打つ。同じ場所が「到着」に変わるので、続けて押した分（1秒以内）は受け付けない
    if (quickTwice()) return;
    U.f4 = false;
    clubTap(a.rec);
  },
  arrive() {
    if (quickTwice()) return;
    const h = H(R.cur),
      i = h.shots.length - 1,
      s = h.shots[i];
    arrive(h);
    U.edit = null;
    save();
    render();
    say(
      strokeNo(h, i) +
        "打目 到着" +
        (s && s.dist
          ? "：" + s.c + " " + s.dist + "Y（実測）"
          : fixPos()
            ? "（距離は測れませんでした）"
            : "（GPSがオフなので距離は測っていません）") +
        "。次は " +
        strokeNo(h, h.shots.length) +
        "打目です。",
      3500,
    );
  },
  sk(a) {
    // ◀ ▶：何打目を入力するかを選ぶ
    const h = H(R.cur),
      i = slotOf(h),
      d = Number(a.sk);
    U.f4 = false;
    if (d < 0) U.edit = Math.max(0, i - 1);
    else if (i >= h.shots.length) return;
    else if (h.shots[i] === openShot(h)) {
      arrive(h); // 到着を押さずに次へ：今いる場所を到着にする
      U.edit = null;
    } else U.edit = i + 1;
    save();
    render();
    const c = document.getElementById("strokecard");
    if (c) c.scrollIntoView({ block: "start" });
  },
  ed(a) {
    // 記録した打の一覧で押した打へ移る
    U.edit = Number(a.ed);
    U.f4 = false;
    render();
    const c = document.getElementById("strokecard");
    if (c) c.scrollIntoView({ block: "start" });
  },
  edend() {
    U.edit = null;
    render();
  },
  del() {
    const h = H(R.cur),
      i = slotOf(h);
    if (h.shots[i]) delShot(i);
  },
  gs(a) {
    adjustShots(H(R.cur), Number(a.gs));
  },
  add() {
    addStroke();
    say("番手なしで1打足しました（今 " + strokes(H(R.cur)) + "打）。", 3000);
  },
  f4() {
    U.f4 = !U.f4;
    render();
  },
  f4go() {
    f4Go();
  },
  fd(a) {
    setFeel("dir", a.fd);
  },
  fh(a) {
    setFeel("hit", a.fh);
  },
  lie(a) {
    // 球の場所を押す（まだ到着を押していなければ、到着の合図も兼ねる）
    arrive(H(R.cur), a.lie);
    save();
    render();
  },
  putt(a) {
    const h = H(R.cur);
    startRound();
    h.putts = Math.max(0, h.putts + Number(a.putt));
    if (h.quick != null && h.putts > h.quick - 1) h.putts = h.quick - 1; // v73：かんたん入力の合計より多くしない
    save();
    render();
  },

  /* かんたん入力（合計打数と、うちパット） */
  simple(a) {
    R.simple = a.simple === "1";
    save();
    render();
  },
  q(a) {
    const h = H(R.cur),
      d = D[R.cur - 1],
      v = h.quick != null ? h.quick : strokes(h),
      q = Number(a.q);
    startRound();
    if (h.quick == null) h.qWas = h.putts; // かんたん入力を始める前のパット数を覚えておく（「入力を消す」で戻す）
    h.quick = Math.max(1, v ? v + q : q > 0 ? d.p : d.p - 1); // 未入力なら最初の＋でパー
    if (h.putts > h.quick - 1) h.putts = h.quick - 1; // パットは合計より少なく
    save();
    render();
  },
  qp(a) {
    const h = H(R.cur);
    if (h.quick == null) {
      say("先に合計打数を入れてください。", 3000);
      return;
    }
    h.putts = Math.max(0, Math.min(h.quick - 1, h.putts + Number(a.qp)));
    h.qp = true; // かんたん入力でパットを入れた印
    save();
    render();
  },
  qclear() {
    // かんたん入力を消して、1打ごとの記録に戻す。パット数も、かんたん入力を始める前の数に戻す
    const h = H(R.cur);
    delete h.quick;
    if (h.qWas != null) h.putts = h.qWas;
    else if (h.qp) h.putts = 0; // 前の版で入れたかんたん入力（始める前の数を覚えていない）
    delete h.qWas;
    delete h.qp;
    save();
    render();
  },

  /* グリーンの位置の登録 */
  gfix() {
    const p = fixPos();
    if (!p) {
      say("GPSをオンにして、現在地が取れてから押してください。", 5000);
      return;
    }
    const n = R.cur,
      old = D[n - 1].gc,
      moved = old ? yardsTo(old, p) : null;
    if (moved != null && moved > 150) {
      say("今の位置は登録済みのグリーンから" + moved + "Y離れています。グリーン上で押してください。", 6000);
      return;
    }
    R.fix = R.fix || {};
    R.fix[CO.id] = R.fix[CO.id] || {};
    R.fix[CO.id][n] = [Math.round(p[0] * 1e5) / 1e5, Math.round(p[1] * 1e5) / 1e5];
    applyCourse();
    save();
    render();
    say(n + "番のグリーンを登録しました" + (moved != null ? "（" + moved + "Y移動）" : "") + "。", 5000);
  },
  gunfix() {
    const n = R.cur;
    if (R.fix && R.fix[CO.id]) delete R.fix[CO.id][n];
    applyCourse();
    save();
    render();
    say(n + "番のグリーンを元の位置に戻しました。", 4000);
  },

  /* スコア画面 */
  async rcopy() {
    await copyResult();
  },
  async rshare() {
    await shareResult();
  },
  async csv() {
    U.csv = true;
    render();
    const t = document.getElementById("csvbox");
    if (!t) return;
    t.focus();
    t.select();
    try {
      await navigator.clipboard.writeText(t.value);
      say("コピーしました。", 2500);
    } catch (er) {
      say("長押しでコピーしてください。", 3000);
    }
  },
  hsave() {
    saveRound();
  },
  backr() {
    if (!backRound()) return;
    save();
    render();
    window.scrollTo(0, 0);
    say("前のラウンドの続きに戻しました。", 4000);
  },
  delundo() {
    if (!undoDel()) return;
    save();
    render();
    say("消した打を元に戻しました（今 " + strokes(H(R.cur)) + "打）。", 3000);
  },
  stale(a) {
    // v74：前の日の記録が残っているとき
    if (a.stale === "new") {
      saveRound(true);
      newRound();
      say("前の記録を履歴に残して、新しいラウンドを始めました。", 4000);
    } else R.staleOk = ymd(); // 今日はもう聞かない
    save();
    render();
    window.scrollTo(0, 0);
  },
  hnew() {
    if (!U.hnew) {
      U.hnew = true; // 1回目は確かめるだけ
      render();
      return;
    }
    U.hnew = false;
    saveRound(true); // v44：今の記録は履歴に残してから始める
    newRound();
    save();
    U.view = "hole";
    render();
    window.scrollTo(0, 0);
    say("新しいラウンドを始めました。", 2500);
  },
  hdel(a) {
    if (U.hdel !== a.hdel) {
      U.hdel = a.hdel; // 1回目は確かめるだけ
      render();
      return;
    }
    U.hdel = null;
    const i = (R.hist || []).findIndex((x) => x.id === a.hdel);
    if (i >= 0) R.hdelLast = { e: R.hist[i], i }; // v44：直前に消した1件は「元に戻す」で戻せる
    R.hist = (R.hist || []).filter((x) => x.id !== a.hdel);
    if (R.rid === a.hdel) R.rid = null;
    save();
    render();
  },
  hopen(a) {
    // v69：履歴の1回分の内訳を開く・閉じる
    U.hopen = U.hopen === a.hopen ? null : a.hopen;
    render();
  },
  async hcopy(a) {
    const x = (R.hist || []).find((y) => y.id === a.hcopy);
    if (!x) return;
    try {
      await navigator.clipboard.writeText(roundText(histRound(x)));
      say(x.date + "の結果をコピーしました。", 3000);
    } catch (er) {
      say("コピーできませんでした。", 3000);
    }
  },
  hundo() {
    const d = R.hdelLast;
    if (!d || !d.e) return;
    R.hist = R.hist || [];
    if (!R.hist.some((x) => x.id === d.e.id)) R.hist.splice(Math.min(d.i, R.hist.length), 0, d.e);
    delete R.hdelLast;
    save();
    render();
    say(d.e.date + "の履歴を元に戻しました。", 3000);
  },
  hslim() {
    if (!U.hslim) {
      U.hslim = true; // 1回目は確かめるだけ
      render();
      return;
    }
    U.hslim = false;
    const n = slimOld();
    save();
    render();
    say(n + "回分の1打ごとの記録を消しました。", 4000);
  },

  /* 「番手の距離」画面 */
  tee(a) {
    R.tee = a.tee;
    save();
    render();
  },
  gm(a) {
    // 用語：覚える／一覧・さがす
    U.gm = a.gm;
    U.gshow = false;
    render();
  },
  gshow() {
    U.gshow = true;
    render();
  },
  gknow(a) {
    // 覚える：「覚えた」「まだ」を押して次の用語へ
    if (a.gknow === "1") R.gl[U.gc] = 1;
    else delete R.gl[U.gc];
    save();
    U.gc = glNext(U.gc);
    U.gshow = false;
    render();
  },
  gmark(a) {
    // 一覧：覚えた／まだ を切り替える（画面は作り直さず、ボタンだけ変える）
    const t = a.gmark,
      on = !R.gl[t];
    if (on) R.gl[t] = 1;
    else delete R.gl[t];
    save();
    const b = [...document.querySelectorAll("[data-gmark]")].find((x) => x.dataset.gmark === t);
    if (b) {
      b.className = on ? "act" : "ghost";
      b.textContent = on ? "覚えた" : "まだ";
      b.setAttribute("aria-pressed", on);
    }
  },
  swing(a) {
    R.swing = a.swing;
    R.swd = ymd(); // v85：切り替えた日（別の日のラウンドへ持ち越さない）
    save();
    render();
    say("番手の勧めを、" + SWING[a.swing] + "の距離にしました。", 2500);
  },
  // v67：番手の選び方（合計で選ぶ／キャリーで選ぶ）
  jump(a) {
    // v71：「番手の距離」画面の中を移動する
    const e = document.getElementById(a.jump);
    if (e) e.scrollIntoView({ block: "start" });
  },
  clall() {
    // v71：番手ごとの記録を全部開く／閉じる
    const any = R.clubs.some((c) => U.clOpen && U.clOpen[c.name]);
    U.clOpen = {};
    if (!any) R.clubs.forEach((c) => (U.clOpen[c.name] = 1));
    render();
  },
  pick(a) {
    R.pick = a.pick;
    save();
    render();
    say("番手を、" + (a.pick === "c" ? "キャリー" : "合計（キャリー＋ラン）") + "で選ぶようにしました。", 2500);
  },
  shotsw(a) {
    editSwing(a.shotsw);
  },
  wset(a) {
    // v45：腰高の一覧のボタン。v57：自分で入れた値を消して、練習の記録に戻す
    const c = R.clubs[a.wset];
    if (!c) return;
    delete c.waist;
    save();
    render();
    say(c.name + "の腰高を、練習の記録（" + waistOf(c) + "Y）に戻しました。", 3000);
  },
  prop(a) {
    const p = distProposals().find((x) => x.name === a.prop),
      c = R.clubs.find((x) => x.name === a.prop);
    if (!p || !c) return;
    c.dist = p.to;
    save();
    render();
    say(c.name + "を" + p.to + "Yにしました（前は" + p.from + "Y）。", 4000);
  },
  // v70：設定を、練習の記録に合わせる（"番手:振り"）
  gap(a) {
    const [name, sw] = a.gap.split(":"),
      g = distGaps().find((x) => x.name === name && x.sw === sw),
      c = R.clubs.find((x) => x.name === name);
    if (!g || !c) return;
    U.gapUndo = { name, clubs: JSON.stringify(R.clubs) };
    if (sw === "h") c.half = g.y;
    else c.dist = g.y;
    save();
    render();
    say(name + "の" + SWING[sw] + "を" + g.y + "Yにしました（前は" + g.now + "Y）。", 4000);
  },
  gapok(a) {
    const [name, sw] = a.gapok.split(":"),
      g = distGaps().find((x) => x.name === name && x.sw === sw);
    if (!g) return;
    R.gapOk = R.gapOk || {};
    R.gapOk[name + sw] = g.y; // 記録がここからさらに変わったら、また知らせる
    save();
    render();
    say(name + "の" + SWING[sw] + "は、" + g.now + "Yのままにします。", 3000);
  },
  gapundo() {
    const u = U.gapUndo;
    U.gapUndo = null;
    if (u) {
      R.clubs = JSON.parse(u.clubs);
      save();
    }
    render();
    if (u) say(u.name + "を元の値に戻しました。", 3000);
  },
  gapall() {
    if (!U.gapArm) {
      U.gapArm = true; // 1回目は確かめるだけ
      render();
      return;
    }
    U.gapArm = false;
    const g = distGaps();
    U.gapUndo = { name: "まとめて合わせた番手", clubs: JSON.stringify(R.clubs) };
    g.forEach((x) => {
      const c = R.clubs.find((k) => k.name === x.name);
      if (x.sw === "h") c.half = x.y;
      else c.dist = x.y;
    });
    save();
    render();
    say(g.length + "か所を、練習の記録に合わせました。", 4000);
  },
  cadd() {
    try {
      const c = parseCourse(document.getElementById("cjson").value);
      R.courses = R.courses || {};
      R.courses[c.id] = c;
      save();
      setCourse(c.id);
      say("「" + c.name + "」を追加して切り替えました。", 4000);
      render();
    } catch (er) {
      say(er.message, 7000);
    }
  },
  menu(a) {
    // v72：次の練習の球数
    U.menu = Number(a.menu);
    render();
  },
  async mcopy() {
    const t = menuText(U.menu || 70);
    try {
      await navigator.clipboard.writeText(t);
      say("メニューをコピーしました。", 3000);
    } catch (er) {
      say("コピーできませんでした。画面を写真に撮ってください。", 4000);
    }
  },
  async ccopy() {
    const t = courseJson();
    try {
      await navigator.clipboard.writeText(t);
      say("今のコースのデータをコピーしました。", 3000);
    } catch (er) {
      document.getElementById("cjson").value = t;
      say("枠に表示しました。長押しでコピーしてください。", 4000);
    }
  },
  cdel() {
    if (COURSES.indexOf(CO) >= 0) return; // 最初から入っているコースは消せない
    if (roundSummary().n) {
      say("記録中のラウンドがあります。先に履歴へ保存して、新しいラウンドを始めてください。", 6000);
      return;
    }
    if (!U.cdel) {
      U.cdel = true; // 1回目は確かめるだけ
      render();
      return;
    }
    U.cdel = false;
    const gone = CO.id;
    setCourse(COURSES[0].id);
    delete R.courses[gone];
    save();
    render();
    say("コースを消しました。", 3000);
  },
  async bk(a) {
    if (DEMO) {
      say("お試しモード中は、控えの書き出し・読み込みはできません。", 4000);
      return;
    }
    if (a.bk === "copy") await copyBackup();
    else if (a.bk === "file") await saveBackupFile();
    else loadBackup();
  },
  unlock() {
    unlock(document.getElementById("imgpw").value);
  },

  /* お試しモード */
  demo(a) {
    if (a.demo === "on") {
      // 今の記録をコピーして、ラウンドだけ空にしたものを、お試し用の保存場所に置く
      try {
        save();
        const c = JSON.parse(JSON.stringify(R));
        c.holes = {};
        c.cur = 1;
        c.rid = null;
        c.rdate = null;
        c.rounds = {};
        c.gps = true;
        localStorage.setItem(KEY + "-demo", JSON.stringify(c));
        localStorage.setItem(KEY + "-mode", "demo");
        location.reload();
      } catch (er) {
        say("お試しモードを始められません（この端末に保存できません）。", 5000);
      }
      return;
    }
    try {
      localStorage.removeItem(KEY + "-mode");
      localStorage.removeItem(KEY + "-demo");
    } catch (er) {}
    location.reload();
  },
  sim(a) {
    const path = holePath(D[R.cur - 1]);
    if (!path) {
      say("このホールは座標がないため、位置を動かせません。", 4000);
      return;
    }
    const L = pathMeters(path) / YARD, // ティーからグリーンまでの道のり
      cur = SIM.r == null ? L : SIM.r;
    simSet(a.sim === "tee" ? L : a.sim === "fwd" ? Math.max(0, cur - 50) : a.sim === "near" ? 30 : 0);
    render();
    say("立つ場所：グリーン中央まで " + G.y + "Y", 2500);
  },

  /* そのほか（GPS・1打戻す・グリーンに乗った・残りの手入力・記録を消す） */
  act(a) {
    if (ACT[a.act]) ACT[a.act](H(R.cur));
  },
};

/** 貼り付けた控えを読み込む（1回目は中身を確かめて知らせるだけ。2回目で読み込む） */
function loadBackup() {
  const box = document.getElementById("bktext"),
    t = ((box && box.value) || "").trim();
  U.bkText = t;
  if (!t) {
    say("控えの文を貼り付けるか、ファイルを選んでください。", 4000);
    return;
  }
  let o;
  try {
    o = readBackup(t);
  } catch (er) {
    U.bkArm = false;
    U.bkInfo = er.message;
    render();
    say(er.message, 6000);
    return;
  }
  if (!U.bkArm) {
    U.bkArm = true;
    U.bkInfo = backupSummary(o) + "。もう一度押すと読み込みます。";
    render();
    return;
  }
  U.bkArm = false;
  applyBackup(o);
  U.bkText = "";
  U.bkInfo = "読み込みました。" + backupSummary(o) + (U.clubNote ? "。" + U.clubNote : "");
  render();
  say("控えを読み込みました。", 4000);
}

document.addEventListener("click", async (e) => {
  U.tapAt = Date.now(); // v77：新しい版への読み直しを、操作の直後は待つ
  // お試しモード：ホール図をタップした場所に立つ
  const svg = e.target.closest && e.target.closest("svg[data-hm]");
  if (svg && DEMO && R.gps) {
    simFree(holeMapPos(svg, e.clientX, e.clientY));
    render();
    say("立つ場所：グリーン中央まで " + G.y + "Y", 2500);
    return;
  }
  const b = e.target.closest("button,tr[data-hole]");
  if (!b) return;
  const a = b.dataset,
    name = Object.keys(ON_CLICK).find((k) => a[k] != null);
  if (!name || ghostTap(e, name)) return;
  const was = U.view + R.cur + H(R.cur).green;
  U.lastTap = { x: e.clientX, y: e.clientY, name, at: Date.now(), moved: false };
  const p = ON_CLICK[name](a);
  U.lastTap.moved = was !== U.view + R.cur + H(R.cur).green;
  await p;
});

/*
 * 図のフリック：図（data-swipe）の上で指1本を左右に50px以上払うと、前後のホールの図にする。
 * 左へ払う＝次のホール、右へ払う＝前のホール。縦のスクロールや2本指の拡大は、そのまま。
 */
let swipe0 = null;
document.addEventListener(
  "touchstart",
  (e) => {
    const t = e.target.closest && e.target.closest("[data-swipe]");
    swipe0 =
      t && e.touches.length === 1
        ? { x: e.touches[0].clientX, y: e.touches[0].clientY, at: Date.now() }
        : null;
  },
  { passive: true },
);
document.addEventListener(
  "touchend",
  (e) => {
    if (!swipe0) return;
    const c = e.changedTouches[0],
      dx = c.clientX - swipe0.x,
      dy = c.clientY - swipe0.y,
      ok = Math.abs(dx) >= 50 && Math.abs(dx) > Math.abs(dy) * 1.5 && Date.now() - swipe0.at < 800;
    swipe0 = null;
    if (ok) picStep(dx < 0 ? 1 : -1);
  },
  { passive: true },
);
// v71：番手ごとの記録で、開いている番手を覚える（描き直しても閉じないように。toggle は伝わらないので capture で受ける）
document.addEventListener(
  "toggle",
  (e) => {
    const t = e.target;
    if (t.dataset && t.dataset.keep) {
      (U.keep = U.keep || {})[t.dataset.keep] = t.open; // v73：ホール画面の「くわしい説明」
      return;
    }
    if (!t.dataset || !t.dataset.cl) return;
    U.clOpen = U.clOpen || {};
    if (t.open) U.clOpen[t.dataset.cl] = 1;
    else delete U.clOpen[t.dataset.cl];
    const b = document.querySelector("[data-clall]");
    if (b) b.textContent = Object.keys(U.clOpen).length ? "全部閉じる" : "全部開く";
  },
  true,
);
document.addEventListener("touchcancel", () => (swipe0 = null), { passive: true });

// 用語をさがす欄：1文字ごとに、その場で絞り込む
document.addEventListener("input", (e) => {
  const t = e.target;
  if (t.dataset && t.dataset.gq != null) {
    U.gq = t.value;
    glFilter();
  }
  // v83：教えをさがす欄
  if (t.dataset && t.dataset.lsq != null) {
    U.lsq = t.value;
    lsFilter();
  }
});

document.addEventListener("change", (e) => {
  const t = e.target;
  if (t.id === "pick") {
    moveTo(Number(t.value));
    return;
  }
  if (t.id === "csel" || t.id === "csel2") {
    setCourse(t.value);
    U.cdel = false;
    render();
    return;
  }
  if (t.id === "hsel") {
    U.hcourse = t.value;
    render();
    return;
  }
  if (t.id === "bkfile") {
    // 控えのファイルを選んだ：中身を貼り付け欄に入れる（読み込みは、ボタンを押してから）
    const f = t.files && t.files[0];
    if (!f) return;
    if (f.size > 3000000) {
      say("ファイルが大きすぎます。控えのファイルを選んでください。", 5000);
      return;
    }
    f.text().then((txt) => {
      U.bkText = txt;
      U.bkArm = false;
      U.bkInfo = "ファイルを読みました。「控えを読み込む」を押してください。";
      render();
    });
    return;
  }
  // v59：当日の準備のパターの歩数のメモ
  if (t.dataset && t.dataset.pputt != null) {
    prepState().pt[t.dataset.pputt] = t.value.slice(0, 60);
    save();
    say(t.dataset.pputt + "のメモを残しました。", 2000);
    return;
  }
  // 用語の分類
  if (t.dataset && t.dataset.gk != null) {
    U.gk = t.value;
    U.gc = null;
    U.gshow = false;
    render();
    return;
  }
  // 腰高スイングの距離の入力欄（空にすると、目安か55%に戻す）
  const wi = t.dataset && t.dataset.waist;
  if (wi != null) {
    const c = R.clubs[wi];
    if (t.value === "") {
      delete c.waist;
      save();
      render();
      say(
        c.name +
          "の腰高を、" +
          (waistRec(c.name) ? "練習の記録" : "仮の値") +
          "（" +
          waistOf(c) +
          "Y）に戻しました。",
        2500,
      );
      return;
    }
    const v = Number(t.value);
    if (!(v > 0 && v <= 350)) {
      say("1から350までの数字を入力してください。", 3000);
      return;
    }
    c.waist = Math.round(v);
    save();
    refreshDist(wi);
    say(c.name + "の腰高を" + c.waist + "Yにしました。", 2500);
    return;
  }
  // ハーフスイングの距離の入力欄（空にすると、スリークォーターの9割に戻す）
  const hi = t.dataset && t.dataset.half;
  if (hi != null) {
    const c = R.clubs[hi];
    if (t.value === "") {
      delete c.half;
      save();
      render();
      say(c.name + "のハーフを、スリークォーターの9割（" + halfOf(c) + "Y）に戻しました。", 2500);
      return;
    }
    const v = Number(t.value);
    if (!(v > 0 && v <= 350)) {
      say("1から350までの数字を入力してください。", 3000);
      return;
    }
    c.half = Math.round(v);
    save();
    refreshDist(hi);
    say(c.name + "のハーフを" + c.half + "Yにしました。", 2500);
    return;
  }
  // 番手の距離の入力欄
  const i = t.dataset && t.dataset.dist;
  if (i == null) return;
  const v = Number(t.value);
  if (!(v > 0 && v <= 350)) {
    say("1から350までの数字を入力してください。", 3000);
    return;
  }
  R.clubs[i].dist = Math.round(v);
  save();
  refreshDist(i);
  say(R.clubs[i].name + "を" + R.clubs[i].dist + "Yにしました。", 2500);
});

// 控えの貼り付け欄：描き直しても消えないように、打った内容を覚えておく
document.addEventListener("input", (e) => {
  if (e.target.id === "bktext") {
    U.bkText = e.target.value;
    U.bkArm = false;
  }
});

/* ---- 起動 ---- */

load();
applyCourse();
// v85：まだ1打も無く、今日切り替えてもいないなら、振りはハーフから（コーチ：ラウンドはハーフが基本）。
// 前は、新しいスマホの1番や、前の日に家で切り替えたあとの1番が、スリークォーターの距離のままだった
if (!roundSummary().n && R.swd !== ymd()) R.swing = "h";
render();
if (U.clubNote) say(U.clubNote, 9000); // 番手の距離を新しい世代に合わせたときだけ
if (R.gps) gpsOn();

// GPSの「◯秒前」の表示と図を、5秒ごとに新しくする
setInterval(() => {
  if (R.gps && U.view === "hole") refreshGps();
}, 5000);

// 保存係（sw.js）を登録する。電波のない場所でも開けるように、アプリのファイルを端末に保存する係
if ("serviceWorker" in navigator) {
  const register = () =>
    navigator.serviceWorker.register("sw.js", { updateViaCache: "none" }).catch(() => {});
  // 画面の読み込みが終わってから登録する（もう終わっていれば、すぐ登録する）
  if (document.readyState === "complete") register();
  else addEventListener("load", register);
}

// 新しい版の保存係に切り替わったら、1回だけ読み直して新しい版の画面にする
if ("serviceWorker" in navigator && navigator.serviceWorker.controller) {
  let reloaded = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (reloaded) return;
    reloaded = true;
    // v77：入力の途中や、押した直後（5秒以内）は待つ。打数などの記録は押すたびに保存ずみなので、消えるのは入力中の字だけ
    const go = () => {
      const e = document.activeElement,
        typing = e && /^(INPUT|TEXTAREA)$/.test(e.tagName) && e.value !== "" && !e.readOnly;
      if (document.visibilityState === "visible" && (typing || Date.now() - (U.tapAt || 0) < 5000)) setTimeout(go, 1000);
      else location.reload();
    };
    go();
  });
}

autoUnlock();

/**
 * 引っ越しの後片付け。
 * 前の版（v28 まで）の保存係は、端末に「古い入口」（前の版の画面）を保存している。
 * 新しい保存係に切り替わる前に、電波なしでその入口から開くと、前の版が動いて、記録が2か所に分かれてしまう。
 * それを防ぐために、古い入口を今の画面に入れ替えておく。
 * （新しい保存係に切り替わると、古い保存場所ごと消えるので、ここは何もしなくなる）
 */
async function retireOldEntrances() {
  try {
    const names = (await caches.keys()).filter((k) => k.startsWith("twinlakes-"));
    if (!names.length) return;
    // 先に開いておく。このあと新しい保存係が古い保存場所を消しても、
    // 開いてあるものに書くだけなので、消えた保存場所を作り直してしまうことがない
    const olds = await Promise.all(names.map((k) => caches.open(k)));
    const r = await fetch(location.href.split(/[?#]/)[0]), // 今開いている画面そのもの
      html = r.ok ? await r.text() : "";
    if (html.indexOf('<script id="boot">') < 0) return; // 今の版の画面を取れなかったら、何もしない
    for (const c of olds)
      for (const u of ["./", "index.html"])
        await c.put(u, new Response(html, { headers: { "Content-Type": "text/html; charset=utf-8" } }));
  } catch (e) {}
}
retireOldEntrances();

/* v44：ブラウザに「この記録を長く保存してほしい」と頼む（空き容量が少ないときに消されにくくする）。結果は「記録の控え」の欄に出す */
(async () => {
  try {
    if (!READ_ONLY && navigator.storage && navigator.storage.persist) {
      U.persist = (await navigator.storage.persisted()) || (await navigator.storage.persist());
      if (U.view === "clubs") render();
    }
  } catch (e) {}
})();

window.APP_READY = true; // 起動が終わった印（自動テストが待つのに使う）
