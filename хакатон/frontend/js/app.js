/* =====================================================================
   Progresio — клиентская логика (ванильный JS)
   ===================================================================== */
const API = "/api";

/* Безопасное чтение состояния: повреждённый localStorage раньше убивал
   весь скрипт на старте (и «лента не работала»). Теперь чиним и едем дальше. */
function safeParse(key) {
  try { return JSON.parse(localStorage.getItem(key) || "null"); }
  catch (_) { localStorage.removeItem(key); return null; }
}

const state = {
  token: localStorage.getItem("progresio_token") || null,
  user: safeParse("progresio_user"),
  adminToken: localStorage.getItem("progresio_admin_token") || null,
  chatId: null,
  currentLesson: null,          // { type: 'builtin'|'teacher', data }
  currentCourseSlug: null,
  teacherCourseId: null,
  directChatId: null,
  directPeerName: null,
  chatKind: null,
  chatPoll: null,
  regRole: "student",
  aiEngine: "",
};

const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);

function b64encode(str) { return btoa(unescape(encodeURIComponent(str))); }
function b64decode(b64) { return decodeURIComponent(escape(atob(b64))); }

function escapeHtml(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

async function api(path, method = "GET", body = null, token = state.token) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = "Bearer " + token;
  const res = await fetch(API + path, { method, headers, body: body ? JSON.stringify(body) : null });
  let data = {};
  try { data = await res.json(); } catch (_) {}
  if (!res.ok) throw new Error(data.detail || "Что-то пошло не так. Попробуй ещё раз.");
  return data;
}

/* --- Тосты вместо alert() --- */
function toast(message, type = "") {
  const box = $("#toast-box");
  if (!box) return;
  const el = document.createElement("div");
  el.className = "toast " + type;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

/* --- Тема (светлая / тёмная) --- */
function currentTheme() { return document.documentElement.dataset.theme || "dark"; }
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("progresio_theme", theme);
  const btn = $("#theme-toggle");
  if (btn) {
    btn.textContent = theme === "light" ? "☀️" : "🌙";
    btn.title = theme === "light" ? "Включить тёмную тему" : "Включить светлую тему";
  }
}
function bindTheme() {
  applyTheme(currentTheme());
  $("#theme-toggle").addEventListener("click", () => {
    applyTheme(currentTheme() === "light" ? "dark" : "light");
  });
}

/* --- Снег --- */
function snowPreferred() {
  const saved = localStorage.getItem("progresio_snow");
  if (saved === "1" || saved === "0") return saved === "1";
  return new Date().getMonth() === 11;   // декабрь — снег по умолчанию
}
function spawnSnow() {
  const layer = $("#snow-layer");
  if (!layer) return;
  layer.innerHTML = "";
  // Снег всегда падает, но живёт ЗА контентом (z-index ниже карточек),
  // поэтому не мешает читать и нажимать. При «уменьшении движения»
  // в системе — его меньше и он медленнее.
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const count = reduced ? 18 : (window.innerWidth < 700 ? 34 : 64);
  for (let i = 0; i < count; i++) {
    const flake = document.createElement("span");
    flake.className = "snowflake";
    const size = 2.5 + Math.random() * 6;
    flake.style.left = Math.random() * 100 + "vw";
    flake.style.width = size + "px";
    flake.style.height = size + "px";
    flake.style.setProperty("--dur", (reduced ? 18 + Math.random() * 12 : 8 + Math.random() * 10) + "s");
    flake.style.setProperty("--delay", (-Math.random() * 18) + "s");
    flake.style.setProperty("--dx", (Math.random() * 14 - 7) + "vw");
    layer.appendChild(flake);
  }
}
function applySnow(on) {
  localStorage.setItem("progresio_snow", on ? "1" : "0");
  const btn = $("#snow-toggle");
  if (btn) btn.setAttribute("aria-pressed", on ? "true" : "false");
  const layer = $("#snow-layer");
  if (!layer) return;
  if (on) spawnSnow(); else layer.innerHTML = "";
}
function bindSnow() {
  applySnow(snowPreferred());
  $("#snow-toggle").addEventListener("click", () => {
    applySnow(localStorage.getItem("progresio_snow") !== "1");
  });
}

/* --- Навигация --- */
function showView(name) {
  $$(".view").forEach((v) => (v.hidden = true));
  const el = $("#view-" + name);
  if (el) el.hidden = false;
  $$(".topnav a").forEach((a) => a.classList.toggle("active", a.dataset.nav === name));
  window.scrollTo(0, 0);
  const loaders = {
    dashboard: loadDashboard, landing: renderLanding, feed: loadFeed,
    leaderboard: loadLeaderboard, chats: loadChats, teacher: loadTeacher,
    admin: openAdmin,
  };
  if (loaders[name]) {
    Promise.resolve().then(loaders[name]).catch((err) => toast(err.message || "Не удалось загрузить раздел", "error"));
  }
}

document.addEventListener("click", (e) => {
  const nav = e.target.closest("[data-nav]");
  if (!nav) return;
  e.preventDefault();
  const name = nav.dataset.nav;
  if (name === "admin") { openAdmin(); return; }
  if (name === "teacher" && !(state.user && state.user.role === "teacher")) return;
  if (!state.token && name !== "landing") { showView("landing"); return; }
  showView(name);
});

/* --- Загрузочный экран --- */
const LOADER_LINES = [
  "Загружаем знания…",
  "Подтягиваем уроки…",
  "Проверяем страйк…",
  "Полируем звёзды…",
];
function startLoader(done) {
  const fill = $("#loader-fill");
  const sub = $("#loader-sub");
  let w = 0;
  const t = setInterval(() => { w += 14; fill.style.width = Math.min(w, 100) + "%"; }, 280);
  if (sub) sub.textContent = LOADER_LINES[Math.floor(Math.random() * LOADER_LINES.length)];
  setTimeout(() => { clearInterval(t); $("#loader").classList.add("done"); done(); }, 2100);
}

/* --- Инициализация --- */
async function init() {
  bindTheme(); bindSnow(); bindEngine();
  bindAuth(); bindChat(); bindConsent(); bindFeed(); bindLeaderboard(); bindChats(); bindTeacher(); bindAdmin();

  startLoader(async () => {
    $("#topbar").hidden = false;
    if (state.token && state.user) {
      try {
        const me = await api("/auth/me");
        state.user = me;
        localStorage.setItem("progresio_user", JSON.stringify(me));
        showLoggedIn();
        showView("dashboard");
      } catch (_) { logout(); showLoggedOut(); showView("landing"); }
    } else if (state.token) {
      try {
        const me = await api("/auth/me");
        state.user = me;
        localStorage.setItem("progresio_user", JSON.stringify(me));
        showLoggedIn(); showView("dashboard");
      } catch (_) { logout(); showLoggedOut(); showView("landing"); }
    } else {
      showLoggedOut();
      renderLanding();
      showView("landing");
    }
    if (!localStorage.getItem("progresio_consent")) $("#consent-banner").hidden = false;
  });
}

function showLoggedIn() {
  $("#btn-login").hidden = true; $("#btn-logout").hidden = false;
  $("#user-chip").hidden = false;
  $("#user-chip").textContent = state.user.username;
  if (state.user.role === "teacher") $("#nav-teacher").hidden = false;
  refreshChips();
}
function showLoggedOut() {
  $("#btn-login").hidden = false; $("#btn-logout").hidden = true;
  $("#user-chip").hidden = true; $("#rank-chip").hidden = true; $("#streak-chip").hidden = true;
  $("#nav-teacher").hidden = true;
}
function logout() {
  state.token = null; state.user = null;
  localStorage.removeItem("progresio_token"); localStorage.removeItem("progresio_user");
  showLoggedOut(); showView("landing");
}

async function refreshChips() {
  if (!state.token) return;
  try {
    const o = await api("/courses/me/overview");
    const chip = $("#streak-chip"); chip.hidden = false; chip.textContent = "🔥 " + (o.streak || 0);
  } catch (_) {}
  try {
    const r = await api("/social/me/rating");
    const chip = $("#rank-chip"); chip.hidden = false;
    chip.textContent = "⭐ " + r.stars + " · " + r.rank_name;
  } catch (_) {}
}

/* --- Лендинг --- */
const FALLBACK_COURSES = [
  { slug: "python", title: "Python: Основы", emoji: "🐍", description: "Синтаксис, типы, структуры данных и базовые конструкции.", color: "#4b8bbe", level: 1, unlocked: true },
  { slug: "python-pro", title: "Python: Продвинутый", emoji: "🚀", description: "ООП, декораторы, асинхронность, работа с данными и API.", color: "#306998", level: 2, unlocked: true },
  { slug: "english", title: "English: Начальный", emoji: "🇬🇧", description: "База: алфавит, глагол to be, времена и повседневная лексика.", color: "#e75480", level: 1, unlocked: true },
  { slug: "english-pro", title: "English: Разговорный", emoji: "💬", description: "Живое общение: планы, мнения, работа, путешествия и переписка.", color: "#c2185b", level: 2, unlocked: true },
  { slug: "java", title: "Java: Основы", emoji: "☕", description: "Типизация, методы, массивы, коллекции и обработка ошибок.", color: "#f89820", level: 1, unlocked: true },
  { slug: "java-pro", title: "Java: Продвинутый", emoji: "⚡", description: "ООП-приёмы, Stream API, потоки, работа с файлами и сборка.", color: "#e76f00", level: 2, unlocked: true },
];

async function renderLanding() {
  let courses;
  try {
    ({ courses } = await api("/courses/public/courses", "GET", null, null));
  } catch (_) {
    courses = FALLBACK_COURSES;
  }
  $("#landing-courses").innerHTML = courseCards(courses, false);
  $$("#landing-courses .course-card").forEach((c) => {
    if (c.classList.contains("locked")) return;
    c.addEventListener("click", () => { if (!state.token) openAuth("login"); else openCourse(c.dataset.slug); });
  });
}

function courseCards(courses, withProgress) {
  return courses.map((c) => {
    const locked = c.unlocked === false;
    return `<div class="course-card ${locked ? "locked" : ""}" data-slug="${escapeHtml(c.slug)}" style="border-top:3px solid ${escapeHtml(c.color)}">
      <div class="emoji">${c.emoji}</div>
      <h3>${escapeHtml(c.title)} ${c.level === 2 ? '<span class="level-badge">2 ур.</span>' : ""}</h3>
      <p>${escapeHtml(c.description)}</p>
      ${locked ? `<div class="lock-note">🔒 Сначала полностью пройди курс 1-го уровня</div>` : ""}
      ${withProgress && c.lessons_total ? `<div class="course-progress"><div class="progress-bar"><div class="progress-fill" style="width:${c.progress}%"></div></div><div class="progress-label">${c.lessons_done}/${c.lessons_total} уроков · ${c.progress}%</div></div>` : ""}
    </div>`;
  }).join("");
}

/* --- Дашборд --- */
const DASH_TIPS = [
  "🌱 10 минут в день лучше, чем два часа раз в неделю.",
  "🌱 Не понял тему? Напиши Прошке «объясни» — он разберёт именно твой урок.",
  "🌱 Маленькая победа — тоже победа. Расскажи о ней в ленте.",
  "🌱 Прочитал урок — сразу пройди тест, пока мысль свежая.",
  "🌱 Страйк горит, пока ты возвращаешься. Даже один урок держит огонь.",
  "🌱 Ошибка в тесте — это подсказка, а не приговор.",
];
function greetingByHour() {
  const h = new Date().getHours();
  if (h >= 5 && h < 12) return "Доброе утро";
  if (h >= 12 && h < 18) return "Добрый день";
  if (h >= 18 && h < 23) return "Добрый вечер";
  return "Привет";
}

async function loadDashboard() {
  if (!state.token) return;
  $("#dash-greeting").textContent = `${greetingByHour()}, ${state.user.username}!`;
  $("#dash-tip").textContent = DASH_TIPS[Math.floor(Math.random() * DASH_TIPS.length)];
  try {
    const o = await api("/courses/me/overview");
    $("#dash-progress-line").textContent = o.lessons_done
      ? `Пройдено ${o.lessons_done} из ${o.lessons_total} уроков · лучший страйк ${o.best_streak} 🔥`
      : "Пока ни одного урока — самое время начать. Первый шаг всегда самый лёгкий.";
    $("#dash-stats").innerHTML = `
      <div class="stat"><div class="num">${o.lessons_done}</div><div class="lbl">уроков</div></div>
      <div class="stat"><div class="num">${o.streak}</div><div class="lbl">страйк</div></div>
      <div class="stat"><div class="num">${o.courses}</div><div class="lbl">курсов</div></div>`;
  } catch (_) {}

  // «Продолжить с места остановки» — первая незавершённая открытая тема.
  try {
    const { courses } = await api("/courses/courses");
    const active = courses.find((c) => c.unlocked && c.progress < 100) || courses.find((c) => c.unlocked);
    if (active) {
      const detail = await api("/courses/courses/" + active.slug);
      const next = detail.lessons.find((l) => !l.completed && l.unlocked);
      const card = $("#dash-continue");
      if (next) {
        state.currentCourseSlug = active.slug;
        card.hidden = false;
        card.innerHTML = `
          <div class="cc-emoji">${active.emoji}</div>
          <div class="cc-body"><b>Продолжить: ${escapeHtml(next.title)}</b>
          <small>${escapeHtml(active.title)} · ${detail.lessons.filter((l) => l.completed).length}/${detail.lessons.length} пройдено</small></div>
          <button class="btn btn-primary btn-sm" id="continue-btn">Продолжить урок</button>`;
        $("#continue-btn").addEventListener("click", () => openLesson(next.id));
      } else {
        card.hidden = true;
      }
    }
  } catch (_) {}

  try {
    const { courses } = await api("/courses/courses");
    $("#dash-courses").innerHTML = courseCards(courses, true);
    $$("#dash-courses .course-card").forEach((c) => { if (!c.classList.contains("locked")) c.addEventListener("click", () => openCourse(c.dataset.slug)); });
  } catch (_) {}
  try {
    const { courses } = await api("/courses/teacher/courses");
    $("#dash-teacher-courses").innerHTML = courses.length ? courses.map((c) => `
      <div class="course-card" data-tid="${c.id}">
        <div class="emoji">📚</div><h3>${escapeHtml(c.title)}</h3><p>${escapeHtml(c.description || "Курс учителя")} · ${c.points} ⭐</p>
        <div class="progress-label">${c.lessons_done}/${c.lessons_total} уроков</div>
      </div>`).join("") : `<p class="muted">Пока нет курсов от учителей.</p>`;
    $$("#dash-teacher-courses .course-card").forEach((c) => c.addEventListener("click", () => openTeacherCourse(c.dataset.tid)));
  } catch (_) {}
}

/* --- Встроенные курсы и уроки --- */
async function openCourse(slug) {
  state.currentCourseSlug = slug;
  let c;
  try { c = await api("/courses/courses/" + slug); } catch (err) { toast(err.message, "error"); return; }
  $("#course-head").innerHTML = `<div class="emoji">${c.emoji}</div><div><h2>${escapeHtml(c.title)}</h2><p>${escapeHtml(c.description)}</p></div>`;
  $("#course-lessons").innerHTML = c.lessons.map((l) => `
    <div class="lesson-item ${l.completed ? "completed" : ""} ${l.unlocked ? "open" : "locked"}" data-id="${l.id}">
      <div class="lesson-num">${l.completed ? "✓" : l.unlocked ? l.sort : "🔒"}</div>
      <div class="lesson-body"><h4>${escapeHtml(l.title)}</h4><p>${escapeHtml(l.summary)}</p></div>
      <div class="lesson-state ${l.completed ? "done" : ""}">${l.completed ? "Пройден ✓" : l.unlocked ? "Открыт" : "Заблокирован"}</div>
    </div>`).join("");
  $$("#course-lessons .lesson-item.open").forEach((el) => el.addEventListener("click", () => openLesson(el.dataset.id)));
  $$("#course-lessons .lesson-item.locked").forEach((el) => el.addEventListener("click", () => toast("🔒 Сначала пройди предыдущий урок", "error")));
  showView("course");
}

async function openLesson(id) {
  let l;
  try { l = await api("/courses/lessons/" + id); } catch (err) { toast(err.message, "error"); return; }
  state.currentLesson = { type: "builtin", data: l };
  $("#lesson-back").onclick = () => openCourse(state.currentCourseSlug);
  renderLessonCard(l, true);
  showView("lesson");
  // If already completed, show next-lesson actions right away
  if (l.completed) _postLessonActions({ stars_awarded: 0 }).catch(() => {});
}

function readingMinutes(html) {
  const text = String(html || "").replace(/<[^>]+>/g, " ");
  const words = text.split(/\s+/).filter(Boolean).length;
  return { words, minutes: Math.max(1, Math.round(words / 180)) };
}

function renderLessonCard(l, withQuiz) {
  const rt = readingMinutes(l.content);
  $("#lesson-card").innerHTML = `
    <h2>${escapeHtml(l.title)}</h2><div class="lesson-summary muted">${escapeHtml(l.summary || "")}</div>
    <div class="reading-time">📖 ≈ ${rt.minutes} мин чтения · ${rt.words} слов</div>
    <div class="lesson-content">${l.content}</div>
    ${withQuiz && l.quiz ? `<div class="quiz"><h3>Проверь себя</h3><p class="muted">Нужно 60% для прохождения. Не спеши — подумай над каждым вопросом.</p><div id="quiz-questions"></div><div id="quiz-result"></div><button id="quiz-submit" class="btn btn-primary" ${l.completed ? "disabled" : ""}>${l.completed ? "Пройден ✓" : "Проверить ответы"}</button></div>` : ""}`;
  if (withQuiz && l.quiz) bindQuiz(l);
  _attachCopyButtons();
}

function _attachCopyButtons() {
  $$("#lesson-card pre").forEach((pre) => {
    if (pre.querySelector(".copy-btn")) return;
    const code = pre.querySelector("code");
    if (!code) return;
    const btn = document.createElement("button");
    btn.className = "copy-btn";
    btn.textContent = "Копировать";
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      try {
        await navigator.clipboard.writeText(code.textContent);
        btn.textContent = "Скопировано ✓";
        setTimeout(() => { btn.textContent = "Копировать"; }, 2000);
      } catch (_) {
        toast("Выдели код и нажми Ctrl+C", "");
      }
    });
    pre.appendChild(btn);
  });
}

function bindQuiz(l) {
  const qq = $("#quiz-questions");
  l.quiz.forEach((q, qi) => {
    qq.insertAdjacentHTML("beforeend", `<div class="quiz-q"><div class="q-text">${qi + 1}. ${escapeHtml(q.q)}</div><div>${q.options.map((o, oi) => `<button type="button" class="quiz-option" data-q="${qi}" data-o="${oi}">${escapeHtml(o)}</button>`).join("")}</div><div class="quiz-feedback" id="fb-${qi}"></div></div>`);
  });
  $$(".quiz-option").forEach((opt) => opt.addEventListener("click", () => {
    const q = opt.dataset.q;
    $$(`.quiz-option[data-q="${q}"]`).forEach((o) => o.classList.remove("selected"));
    opt.classList.add("selected");
  }));
  $("#quiz-submit").addEventListener("click", () => submitQuiz(l.id));
}

const PASS_LINES = [
  "🎉 Урок пройден! Так держать.",
  "✅ Готово! Ещё один шаг — и ранг выше.",
  "🎉 Пройдено! Мозг доволен, страйк растёт.",
  "✅ Отлично! Ещё одна тема в копилке.",
];
async function submitQuiz(id) {
  const answers = []; let answered = 0;
  state.currentLesson.data.quiz.forEach((_, qi) => {
    const sel = document.querySelector(`.quiz-option[data-q="${qi}"].selected`);
    answers.push(sel ? parseInt(sel.dataset.o) : -1); if (sel) answered++;
  });
  if (answered < state.currentLesson.data.quiz.length) {
    const box = $("#quiz-result"); box.className = "quiz-result fail"; box.textContent = "⚠️ Ответь на все вопросы — и проверим.";
    box.scrollIntoView({ behavior: "smooth", block: "center" }); return;
  }
  const btn = $("#quiz-submit"); btn.disabled = true; btn.textContent = "Проверяем…";
  let r;
  try { r = await api(`/courses/lessons/${id}/submit`, "POST", { answers }); }
  catch (err) { btn.disabled = false; btn.textContent = "Проверить ответы"; toast(err.message, "error"); return; }
  r.results.forEach((res, qi) => {
    const opts = $$(`.quiz-option[data-q="${qi}"]`);
    opts[res.correct].classList.add("correct");
    if (!res.ok && res.your >= 0) opts[res.your].classList.add("wrong");
    if (!res.ok) $(`#fb-${qi}`).textContent = "💡 " + (res.hint || "Попробуй ещё раз");
  });
  const box = $("#quiz-result"); box.className = "quiz-result " + (r.passed ? "pass" : "fail");
  box.innerHTML = r.passed
    ? `${PASS_LINES[Math.floor(Math.random() * PASS_LINES.length)]} ${r.score}% (${r.correct}/${r.total})${r.stars_awarded ? ` · +${r.stars_awarded} ⭐` : ""}. Следующий урок открыт!`
    : `Результат: ${r.score}% (${r.correct}/${r.total}). Нужно ${r.threshold}% — посмотри подсказки и попробуй ещё.`;
  box.scrollIntoView({ behavior: "smooth", block: "center" });
  if (r.passed) {
    btn.textContent = "Пройден ✓"; refreshChips();
    toast(r.stars_awarded ? `+${r.stars_awarded} ⭐ за урок!` : "Урок пройден!", "pass");
    _postLessonActions(r).catch(() => {});
  } else {
    btn.disabled = false; btn.textContent = "Проверить ещё раз";
  }
}

async function _postLessonActions(submitResult) {
  if (!state.currentCourseSlug) return;
  const lessonTitle = (state.currentLesson && state.currentLesson.data) ? state.currentLesson.data.title : "";
  let detail;
  try { detail = await api("/courses/courses/" + state.currentCourseSlug); } catch (_) { return; }
  const done = detail.lessons.filter((l) => l.completed).length;
  const total = detail.lessons.length;
  const next = detail.lessons.find((l) => !l.completed && l.unlocked);
  const allDone = done >= total;

  const container = document.createElement("div");
  container.className = "post-lesson-actions";

  if (allDone) {
    const msg = document.createElement("div");
    msg.className = "course-complete-msg";
    msg.textContent = `🎓 Курс «${detail.title}» полностью пройден! Так держать.`;
    container.appendChild(msg);
  }

  const btnGroup = document.createElement("div");
  btnGroup.className = "post-lesson-btns";

  if (next) {
    const nextBtn = document.createElement("button");
    nextBtn.className = "btn btn-primary btn-sm";
    nextBtn.textContent = "Следующий урок →";
    nextBtn.onclick = () => openLesson(next.id);
    btnGroup.appendChild(nextBtn);
  }

  const shareBtn = document.createElement("button");
  shareBtn.className = "btn btn-ghost btn-sm";
  shareBtn.textContent = "Поделиться в ленте 🌱";
  shareBtn.onclick = () => {
    const stars = submitResult.stars_awarded ? ` +${submitResult.stars_awarded} ⭐` : "";
    const shareText = `Только что прошёл урок «${lessonTitle}»!${stars} Учусь на Progresio 🌱`;
    showView("feed");
    const pt = $("#post-text");
    if (pt) { pt.value = shareText; pt.focus(); }
  };
  btnGroup.appendChild(shareBtn);

  container.appendChild(btnGroup);
  const box = $("#quiz-result") || $("#lesson-card");
  if (box) box.appendChild(container);
}

/* --- Учительские курсы --- */
async function loadTeacher() {
  try {
    const { courses } = await api("/courses/teacher/courses");
    $("#my-teacher-courses").innerHTML = courses.filter((c) => c.teacher_id === state.user.id).map((c) => `
      <div class="my-course" data-tid="${c.id}"><b>${escapeHtml(c.title)}</b><small>${c.points} ⭐ за прохождение · ${c.lessons_total} уроков</small></div>`).join("")
      || `<p class="muted">Ты ещё не создал курсов.</p>`;
    $$("#my-teacher-courses .my-course").forEach((c) => c.addEventListener("click", () => openTeacherCourse(c.dataset.tid)));
  } catch (err) { toast(err.message, "error"); }
}

async function openTeacherCourse(id) {
  state.teacherCourseId = id;
  let c;
  try { c = await api("/courses/teacher/courses/" + id); } catch (err) { toast(err.message, "error"); return; }
  $("#tcourse-head").innerHTML = `<div class="emoji">📚</div><div><h2>${escapeHtml(c.title)}</h2><p>${escapeHtml(c.description || "")} · ${c.points} ⭐ за прохождение · учитель ${escapeHtml(c.teacher)}</p></div>`;
  $("#tcourse-lessons").innerHTML = c.lessons.map((l) => `
    <div class="lesson-item ${l.completed ? "completed" : ""} ${l.unlocked ? "open" : "locked"}" data-tlid="${l.id}">
      <div class="lesson-num">${l.completed ? "✓" : l.unlocked ? l.sort : "🔒"}</div>
      <div class="lesson-body"><h4>${escapeHtml(l.title)}</h4></div>
      <div class="lesson-state ${l.completed ? "done" : ""}">${l.completed ? "Пройден" : l.unlocked ? "Открыт" : "Заблокирован"}</div>
    </div>`).join("") || `<p class="muted">Уроков пока нет.</p>`;
  $$("#tcourse-lessons .lesson-item.open").forEach((el) => el.addEventListener("click", () => openTeacherLesson(el.dataset.tlid)));
  $("#add-lesson-box").hidden = !c.is_owner;
  showView("teacher-course");
}

async function openTeacherLesson(id) {
  let l;
  try { l = await api("/courses/teacher/lessons/" + id); } catch (err) { toast(err.message, "error"); return; }
  state.currentLesson = { type: "teacher", data: l };
  $("#lesson-back").onclick = () => openTeacherCourse(state.teacherCourseId);
  $("#lesson-card").innerHTML = `
    <h2>${escapeHtml(l.title)}</h2><div class="lesson-content">${l.content}</div>
    <div class="quiz"><div id="quiz-result"></div><button id="tlesson-done" class="btn btn-primary">Отметить как пройденный</button></div>`;
  $("#tlesson-done").addEventListener("click", async () => {
    const btn = $("#tlesson-done"); btn.disabled = true; btn.textContent = "Сохраняем…";
    try {
      const r = await api(`/courses/teacher/lessons/${id}/submit`, "POST", { answers: [] });
      const box = $("#quiz-result");
      box.className = "quiz-result pass";
      box.innerHTML = `✅ Урок пройден!${r.awarded_stars ? ` Курс завершён — начислено ${r.awarded_stars} ⭐` : ""}`;
      btn.textContent = "Пройден ✓";
      refreshChips();
    } catch (err) { btn.disabled = false; btn.textContent = "Отметить как пройденный"; toast(err.message, "error"); }
  });
  showView("lesson");
}

function bindTeacher() {
  $("#teacher-course-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/courses/teacher/courses", "POST", {
        title: $("#tc-title").value.trim(), description: $("#tc-desc").value.trim(), points: parseInt($("#tc-points").value) || 0,
      });
      $("#tc-title").value = $("#tc-desc").value = $("#tc-points").value = "";
      loadTeacher();
    } catch (err) { toast(err.message, "error"); }
  });
  $("#teacher-lesson-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api(`/courses/teacher/courses/${state.teacherCourseId}/lessons`, "POST", { title: $("#tl-title").value.trim(), content: $("#tl-content").value });
      $("#tl-title").value = $("#tl-content").value = "";
      openTeacherCourse(state.teacherCourseId);
    } catch (err) { toast(err.message, "error"); }
  });
}

/* --- Лента --- */
function bindFeed() {
  $("#post-send").addEventListener("click", async () => {
    const text = $("#post-text").value.trim(); if (!text) return;
    try {
      await api("/social/posts", "POST", { text });
      $("#post-text").value = ""; toast("Опубликовано 🌱", "pass"); loadFeed();
    } catch (err) { toast(err.message, "error"); }
  });
  document.addEventListener("click", async (e) => {
    const like = e.target.closest("[data-like]");
    if (like) {
      if (like.dataset.busy === "1") return;
      like.dataset.busy = "1"; like.disabled = true;
      try {
        const r = await api(`/social/posts/${like.dataset.like}/like`, "POST");
        like.classList.toggle("liked", r.liked);
        like.textContent = `❤️ ${r.likes}`;
      } catch (err) { toast(err.message, "error"); }
      finally { like.dataset.busy = "0"; like.disabled = false; }
      return;
    }
    const cmt = e.target.closest("[data-cmt]");
    if (cmt) { toggleComments(cmt.dataset.cmt, cmt); return; }
    const sendC = e.target.closest("[data-sendcomment]");
    if (sendC) {
      const postId = sendC.dataset.sendcomment;
      const input = $(`#cmt-input-${postId}`);
      if (input && input.value.trim()) {
        try {
          await api(`/social/posts/${postId}/comments`, "POST", { text: input.value.trim() });
          loadFeed();
        } catch (err) { toast(err.message, "error"); }
      }
    }
  });
}
async function loadFeed() {
  try {
    const { posts } = await api("/social/feed");
    $("#feed-list").innerHTML = posts.map((p) => `
      <div class="post">
        <div class="post-head">
          <span class="post-author">${escapeHtml(p.author)}</span>
          <span class="role-tag ${escapeHtml(p.author_role)}">${escapeHtml(p.author_role)}</span>
          <span class="post-meta">${escapeHtml(p.author_rank)} · ${escapeHtml((p.created_at || "").slice(0, 16).replace("T", " "))}</span>
        </div>
        <div class="post-text">${escapeHtml(p.text)}</div>
        <div class="post-actions">
          <button class="pill ${p.liked ? "liked" : ""}" data-like="${p.id}">❤️ ${p.likes}</button>
          <button class="pill" data-cmt="${p.id}">💬 ${p.comments}</button>
        </div>
        <div class="comments-box" id="cmt-box-${p.id}" hidden></div>
      </div>`).join("") || `<p class="muted">Постов пока нет — стань первым, кто тут что-то напишет 🙂</p>`;
  } catch (err) {
    $("#feed-list").innerHTML = `
      <div class="panel">
        <p class="muted">Не получилось загрузить ленту: ${escapeHtml(err.message)}</p>
        <button class="btn btn-ghost btn-sm" id="feed-retry">Попробовать снова</button>
      </div>`;
    const retry = $("#feed-retry");
    if (retry) retry.addEventListener("click", loadFeed);
  }
}
async function toggleComments(postId, btn) {
  const box = $(`#cmt-box-${postId}`);
  if (!box.hidden) { box.hidden = true; return; }
  box.hidden = false;
  try {
    const p = await api(`/social/posts/${postId}`);
    box.innerHTML = p.comments.map((c) => `<div class="comment"><b>${escapeHtml(c.username)}</b> ${escapeHtml(c.text)}</div>`).join("")
      + `<form class="comment-form" onsubmit="return false"><input id="cmt-input-${postId}" class="input" placeholder="Написать комментарий…" /><button class="btn btn-primary btn-sm" data-sendcomment="${postId}">➤</button></form>`;
  } catch (err) { box.hidden = true; toast(err.message, "error"); }
}

/* --- Рейтинг --- */
const RANK_FLAVOR = {
  "Новичок": "путь начинается",
  "Ученик": "первые шаги сделаны",
  "Знаток": "уже не новичок",
  "Эксперт": "темы щёлкают как орехи",
  "Мастер": "пора учить других",
  "Гуру": "глубина",
  "Профи": "на уровне",
  "Легенда": "о тебе шепчутся в ленте",
  "Гранд-мастер": "почти всё",
  "Архитектор знаний": "вершина",
};
function bindLeaderboard() {}
async function loadLeaderboard() {
  try {
    const me = await api("/social/me/rating");
    $("#my-rating").innerHTML = `<span class="big">${me.stars} ⭐</span><div><b>${escapeHtml(me.rank_name)}</b> · ${escapeHtml(RANK_FLAVOR[me.rank_name] || "ранг " + me.rank_num + "/10")}</div><div class="lb-bar"><i style="width:${me.progress}%"></i></div>`;
  } catch (_) {}
  try {
    const { leaderboard } = await api("/social/leaderboard");
    $("#leaderboard-list").innerHTML = leaderboard.map((u) => `
      <div class="lb-item ${u.place === 1 ? "top1" : ""} ${state.user && u.id === state.user.id ? "me" : ""}">
        <span class="lb-place">${u.place === 1 ? "👑" : u.place}</span>
        <span class="lb-name">${escapeHtml(u.username)}${state.user && u.id === state.user.id ? " · ты" : ""}</span>
        <span class="lb-rank">${escapeHtml(u.rank_name)}</span>
        <div class="lb-bar"><i style="width:${u.progress}%"></i></div>
        <span class="lb-stars">${u.stars} ⭐</span>
      </div>`).join("") || `<p class="muted">Пока пусто. Стань первым в рейтинге!</p>`;
  } catch (err) { toast(err.message, "error"); }
}

/* --- Чаты --- */
function bindChats() {
  let timer;
  $("#chat-search").addEventListener("input", (e) => {
    clearTimeout(timer);
    const q = e.target.value.trim();
    if (q.length < 2) { $("#chat-search-results").innerHTML = ""; return; }
    timer = setTimeout(async () => {
      try {
        const { users } = await api(`/auth/users/search?q=${encodeURIComponent(q)}`);
        $("#chat-search-results").innerHTML = users.map((u) => `<div class="user-row" data-uid="${u.id}" data-name="${escapeHtml(u.username)}"><span>${u.role === "teacher" ? "👩‍🏫" : "🎓"}</span><b>${escapeHtml(u.username)}</b></div>`).join("") || `<p class="muted">Никого не нашёл. Может, опечатка?</p>`;
        $$("#chat-search-results .user-row").forEach((r) => r.addEventListener("click", () => openDirectChat(r.dataset.uid, r.dataset.name)));
      } catch (err) { toast(err.message, "error"); }
    }, 250);
  });
  $("#direct-chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("#direct-chat-input"); const text = input.value.trim(); if (!text) return;
    input.value = "";
    try {
      await api(`/chat/chats/${state.directChatId}/messages`, "POST", { body_b64: b64encode(text) });
      renderDirectMessages(state.directChatId);
    } catch (err) { toast(err.message, "error"); }
  });
}
async function loadChats() {
  try {
    const { chats } = await api("/chat/chats");
    $("#chats-list").innerHTML = chats.map((c) => `
      <div class="chat-row" data-cid="${c.id}" data-kind="${c.kind}" data-peer="${escapeHtml(c.peer_name || "")}">
        <span>${c.kind === "ai" ? "🤖" : "👤"}</span><b>${c.kind === "ai" ? "Прошка" : escapeHtml(c.peer_name)}</b>
      </div>`).join("") || `<p class="muted">Чатов пока нет — найди кого-нибудь через поиск выше.</p>`;
    $$("#chats-list .chat-row").forEach((r) => r.addEventListener("click", () => openChatWindow(r.dataset.cid, r.dataset.peer, r.dataset.kind)));
  } catch (err) { toast(err.message, "error"); }
}
async function openDirectChat(peerId, name) {
  try {
    const c = await api("/chat/chats/direct", "POST", { peer_id: parseInt(peerId) });
    state.directChatId = c.id; state.directPeerName = name;
    openChatWindow(c.id, name, "direct");
    $("#chat-search").value = ""; $("#chat-search-results").innerHTML = "";
  } catch (err) { toast(err.message, "error"); }
}
async function openChatWindow(chatId, name, kind) {
  state.directChatId = chatId;
  state.directPeerName = name || "Собеседник";
  state.chatKind = kind || "direct";
  $("#chat-placeholder").hidden = true; $("#chat-window").hidden = false;
  $("#chat-peer-name").textContent = "💬 " + state.directPeerName;
  if (state.chatPoll) clearInterval(state.chatPoll);
  // Лёгкое автообновление, чтобы новые сообщения появлялись без перезагрузки.
  state.chatPoll = setInterval(() => {
    if (document.hidden) return;
    if (String(state.directChatId) === String(chatId)) renderDirectMessages(chatId);
  }, 5000);
  renderDirectMessages(chatId);
}
function messageSide(m) {
  if (state.chatKind === "ai") return m.role === "assistant" ? "theirs" : "mine";
  // Личный чат: мои сообщения справа, собеседника — слева.
  if (m.sender_id != null) return m.sender_id === state.user.id ? "mine" : "theirs";
  // Старые сообщения без автора безопаснее показать слева.
  return "theirs";
}
async function renderDirectMessages(chatId) {
  try {
    const { messages } = await api(`/chat/chats/${chatId}/messages`);
    $("#chat-window-msgs").innerHTML = messages.map((m) => {
      const mine = messageSide(m) === "mine";
      return `<div class="msg ${mine ? "mine" : "theirs"}">${escapeHtml(b64decode(m.body_b64))}</div>`;
    }).join("");
    $("#chat-window-msgs").scrollTop = 1e9;
  } catch (err) { toast(err.message, "error"); }
}

/* --- ИИ-чат (плавающий) --- */
function bindEngine() {
  api("/ai/health", "GET", null, null).then((h) => {
    state.aiEngine = h.engine || "";
    const badge = $("#chat-engine");
    if (badge) badge.textContent = h.engine === "gigachat" ? "GigaChat" : "локальный режим";
  }).catch(() => {});
}

function bindChat() {
  $("#chat-toggle").addEventListener("click", async () => {
    const p = $("#chat-panel"); p.hidden = !p.hidden;
    if (!p.hidden && !state.chatId && state.token) await ensureChat();
  });
  $("#chat-close").addEventListener("click", () => $("#chat-panel").hidden = true);
  $("#chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("#chat-input"); const text = input.value.trim(); if (!text) return;
    if (!state.token) {
      input.value = "";
      toast("Сначала войди в аккаунт — и я всё покажу 🙂", "error");
      openAuth("login");
      return;
    }
    if (!state.chatId) await ensureChat();
    if (!state.chatId) { toast("Чат не создался. Попробуй ещё раз.", "error"); return; }
    addMsg("user", text); input.value = "";
    const typing = addTyping();
    const started = Date.now();
    try {
      const r = await api(`/chat/chats/${state.chatId}/messages`, "POST", { body_b64: b64encode(text) });
      const answer = r.assistant_message ? b64decode(r.assistant_message.body_b64) : "Хм, я потерял ответ. Повтори вопрос?";
      // Небольшая пауза «на подумать», чтобы ответ не вываливался мгновенно.
      const minWait = Math.min(900 + answer.length * 9, 3200);
      const elapsed = Date.now() - started;
      if (minWait > elapsed) await new Promise((res) => setTimeout(res, minWait - elapsed));
      typing.remove();
      addMsg("assistant", answer);
    } catch (err) {
      typing.remove();
      addMsg("assistant", "Что-то у меня в голове заклинило. Попробуй ещё раз через минутку.");
      toast(err.message, "error");
    }
  });
}
async function ensureChat() {
  try {
    const { chats } = await api("/chat/chats");
    const ai = chats.find((c) => c.kind === "ai");
    state.chatId = ai ? ai.id : (await api("/chat/chats", "POST", { kind: "ai" })).id;
    const { messages } = await api(`/chat/chats/${state.chatId}/messages`);
    $("#chat-messages").innerHTML = "";
    messages.forEach((m) => addMsg(m.role, b64decode(m.body_b64)));
  } catch (err) {
    state.chatId = null;
    toast(err.message, "error");
  }
}
function addMsg(role, text) {
  const box = $("#chat-messages"); const d = document.createElement("div");
  d.className = "msg " + role; d.textContent = text; box.appendChild(d); box.scrollTop = box.scrollHeight;
}
function addTyping() {
  const box = $("#chat-messages");
  const d = document.createElement("div");
  d.className = "msg typing";
  d.innerHTML = "<i></i><i></i><i></i>";
  box.appendChild(d); box.scrollTop = box.scrollHeight;
  return d;
}

/* --- Авторизация --- */
function bindAuth() {
  $("#btn-login").addEventListener("click", () => openAuth("login"));
  $("#hero-login").addEventListener("click", () => openAuth("login"));
  $("#hero-start").addEventListener("click", () => openAuth("register"));
  $("#btn-logout").addEventListener("click", logout);
  $("#auth-close").addEventListener("click", () => { $("#auth-modal").hidden = true; _clearAuthErrors(); });
  $$(".tab").forEach((t) => t.addEventListener("click", () => { _clearAuthErrors(); switchAuthTab(t.dataset.tab); }));
  $$(".role-opt").forEach((r) => r.addEventListener("click", () => {
    $$(".role-opt").forEach((x) => x.classList.remove("active")); r.classList.add("active"); state.regRole = r.dataset.role;
  }));

  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    _clearAuthErrors();
    const btn = e.submitter || $("#login-form .btn-primary");
    if (btn) { btn.disabled = true; btn.textContent = "Входим…"; }
    try {
      const r = await api("/auth/login", "POST", { login: $("#login-login").value.trim(), password: $("#login-password").value });
      setSession(r); $("#auth-modal").hidden = true; showView("dashboard");
    } catch (err) {
      showErr("#login-error", err.message);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Войти"; }
    }
  });
  $("#register-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    _clearAuthErrors();
    const btn = e.submitter || $("#register-form .btn-primary");
    if (btn) { btn.disabled = true; btn.textContent = "Создаём…"; }
    const email = $("#reg-email").value.trim() || null;
    try {
      const r = await api("/auth/register", "POST", { username: $("#reg-username").value.trim(), password: $("#reg-password").value, email, role: state.regRole, consent_data: $("#reg-consent").checked, consent_cookies: $("#reg-consent").checked });
      if (r.email_verification_sent && r.demo_code) {
        state.pendingToken = r.token;
        state.pendingEmail = email;
        $("#demo-code-box").textContent = r.demo_code;
        // Блокируем вкладки, пока идёт верификация
        $$(".tab").forEach((t) => t.disabled = true);
        switchForm("verify");
      } else {
        setSession(r); $("#auth-modal").hidden = true; showView("dashboard");
      }
    } catch (err) {
      showErr("#register-error", err.message);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Создать аккаунт"; }
    }
  });
  $("#verify-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    _clearAuthErrors();
    const btn = e.submitter || $("#verify-form .btn-primary");
    if (btn) { btn.disabled = true; btn.textContent = "Проверяем…"; }
    const email = state.pendingEmail || $("#reg-email").value.trim();
    try {
      await api("/auth/verify-email", "POST", { email, code: $("#verify-code").value.trim() });
      state.token = state.pendingToken;
      const me = await api("/auth/me");
      state.user = me;
      localStorage.setItem("progresio_token", state.token);
      localStorage.setItem("progresio_user", JSON.stringify(me));
      $$(".tab").forEach((t) => t.disabled = false);
      showLoggedIn(); $("#auth-modal").hidden = true; showView("dashboard");
    } catch (err) {
      showErr("#verify-error", err.message);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Подтвердить"; }
    }
  });
}

function _clearAuthErrors() {
  ["#login-error", "#register-error", "#verify-error"].forEach((sel) => {
    const el = $(sel); if (el) el.hidden = true;
  });
}
function setSession(r) { state.token = r.token; state.user = r.user; localStorage.setItem("progresio_token", r.token); localStorage.setItem("progresio_user", JSON.stringify(r.user)); showLoggedIn(); }
function openAuth(tab) { $("#auth-modal").hidden = false; switchAuthTab(tab); }
function switchAuthTab(tab) { $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tab)); $("#login-form").hidden = tab !== "login"; $("#register-form").hidden = tab !== "register"; $("#verify-form").hidden = tab !== "verify"; }
function switchForm(name) { $("#login-form").hidden = true; $("#register-form").hidden = true; $("#verify-form").hidden = name !== "verify"; }
function showErr(sel, msg) { const e = $(sel); e.hidden = false; e.textContent = msg; }

/* --- Админ --- */
function bindAdmin() {
  $("#admin-login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try { const r = await api("/auth/login", "POST", { login: $("#admin-user").value.trim(), password: $("#admin-pass").value }, null); state.adminToken = r.token; localStorage.setItem("progresio_admin_token", r.token); loadAdmin(); }
    catch (err) { $("#admin-login-error").hidden = false; $("#admin-login-error").textContent = err.message; }
  });
  $("#admin-logout").addEventListener("click", () => { state.adminToken = null; localStorage.removeItem("progresio_admin_token"); showView("dashboard"); });
  $("#award-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/social/award", "POST", { username: $("#award-user").value.trim(), stars: parseInt($("#award-stars").value) || 0 }, state.adminToken);
      $("#award-user").value = $("#award-stars").value = ""; toast("Звёзды начислены ⭐", "pass"); loadAdmin();
    } catch (err) { toast(err.message, "error"); }
  });
}
function openAdmin() { if (state.adminToken) loadAdmin(); else { showView("admin"); $("#admin-login").hidden = false; $("#admin-panel").hidden = true; } }
async function loadAdmin() {
  showView("admin"); $("#admin-login").hidden = true; $("#admin-panel").hidden = false;
  try {
    const o = await api("/admin/overview", "GET", null, state.adminToken);
    $("#privacy-note").textContent = `🔒 ${o.privacy_note} Учтено ${o.consented_users} из ${o.total_users}.`;
    $("#admin-stat-cards").innerHTML = `
      <div class="stat"><div class="num">${o.total_users}</div><div class="lbl">пользователей</div></div>
      <div class="stat"><div class="num">${o.consented_users}</div><div class="lbl">дали согласие</div></div>
      <div class="stat"><div class="num">${o.lessons_done}</div><div class="lbl">уроков</div></div>
      <div class="stat"><div class="num">${o.avg_streak}</div><div class="lbl">средний страйк</div></div>`;
    const reg = await api("/admin/registrations", "GET", null, state.adminToken);
    renderRegChart(reg.days);
    const lc = await api("/admin/lessons_by_course", "GET", null, state.adminToken);
    renderCourseChart(lc.courses);
    const rep = await api("/admin/report", "GET", null, state.adminToken);
    $("#admin-report-body").innerHTML = rep.users.length ? rep.users.map((u) => `<tr><td>${u.id}</td><td>${escapeHtml(u.username)}</td><td>${escapeHtml(u.role)}</td><td>⭐${u.stars}</td><td>${escapeHtml(u.email || "—")}</td><td>${u.lessons_done}</td></tr>`).join("") : `<tr><td colspan="6" class="muted">Нет пользователей с согласием.</td></tr>`;
    const act = await api("/admin/activity", "GET", null, state.adminToken);
    const actBody = $("#admin-activity-body");
    if (actBody) {
      actBody.innerHTML = act.activity.length
        ? act.activity.map((a) => `<tr><td>${escapeHtml(a.username)}</td><td>${escapeHtml(a.action)}</td><td>${escapeHtml((a.ts || "").slice(0, 16).replace("T", " "))}</td></tr>`).join("")
        : `<tr><td colspan="3" class="muted">Нет данных</td></tr>`;
    }
  } catch (err) { toast("Ошибка админки: " + err.message, "error"); }
}
function renderRegChart(days) {
  const max = Math.max(1, ...days.map((d) => d.count));
  $("#chart-registrations").innerHTML = days.map((d) => `<div class="bar" style="height:${(d.count / max) * 100}%" data-val="${d.count}"><span class="date">${d.date}</span></div>`).join("");
}
function renderCourseChart(courses) {
  const max = Math.max(1, ...courses.map((c) => c.done));
  $("#chart-courses").innerHTML = courses.map((c) => `<div class="hbar-row"><div class="hbar-label"><span>${c.emoji} ${escapeHtml(c.title)}</span><span>${c.done}</span></div><div class="hbar-track"><div class="hbar-fill" style="width:${(c.done / max) * 100}%;background:${escapeHtml(c.color)}"></div></div></div>`).join("");
}

/* --- Баннер согласий --- */
function bindConsent() {
  $("#consent-accept").addEventListener("click", async () => {
    localStorage.setItem("progresio_consent", "accepted"); $("#consent-banner").hidden = true;
    if (state.token) { try { await api("/auth/consent", "POST", { consent_data: true, consent_cookies: true }); } catch (_) {} }
  });
  $("#consent-decline").addEventListener("click", () => { localStorage.setItem("progresio_consent", "declined"); $("#consent-banner").hidden = true; });
}

init();
