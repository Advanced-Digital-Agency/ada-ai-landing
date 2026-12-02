#!/usr/bin/env node
/**
 * Собирает концепт-сайты из репозиториев организации в статику и монтирует их
 * в frontend/public/works/<slug>. Список витрин — scripts/works.json.
 *
 * Основной сайт ADA отдаёт их как собственные страницы:
 *   https://ada-ai.ru/works/<slug>
 *
 * Источник по умолчанию — GitHub: исходники скачиваются в .works-src/<slug>,
 * поэтому любая правка в репозитории витрины подхватывается при следующей
 * публикации. Для работы без сети: WORKS_SOURCE=local node scripts/build-works.mjs
 * (берёт локальные каталоги conterra/, aureon/, nordline/, olea/).
 *
 * Запуск из корня репозитория: node scripts/build-works.mjs
 * Результат коммитится: Docker-сборка frontend копирует public целиком.
 */
import { execFileSync } from "node:child_process";
import {
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  renameSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const npm = process.platform === "win32" ? "npm.cmd" : "npm";
const npx = process.platform === "win32" ? "npx.cmd" : "npx";
// На Windows npm/npx — это .cmd, которые запускаются только через shell.
const needsShell = process.platform === "win32";

const works = JSON.parse(readFileSync(path.join(root, "scripts", "works.json"), "utf8"));
// Необязательный список слагов: node scripts/build-works.mjs snabprom
const only = process.argv.slice(2);
const useLocal = process.env.WORKS_SOURCE === "local";
const sourcesRoot = path.join(root, ".works-src");

function run(command, args, options = {}) {
  execFileSync(command, args, { stdio: "inherit", shell: needsShell, ...options });
}

/** Скачивает исходники витрины в .works-src/<slug> и возвращает каталог. */
function fetchSource(work) {
  if (useLocal && work.local) {
    return path.join(root, work.local);
  }

  const dir = path.join(sourcesRoot, work.slug);
  mkdirSync(dir, { recursive: true });
  const posixDir = dir.replaceAll("\\", "/");
  const url = `https://codeload.github.com/${work.repo}/tar.gz/refs/heads/main`;

  console.log(`[works] ${work.slug}: обновляю исходники из ${work.repo}`);
  try {
    // Публичные репозитории: tarball без авторизации.
    execFileSync("bash", ["-c", `curl -fsSL "${url}" | tar -xz -C "${posixDir}" --strip-components=1`], {
      stdio: "inherit",
    });
  } catch {
    if (!existsSync(path.join(dir, "package.json"))) {
      console.log(`[works] ${work.slug}: codeload недоступен, пробую через gh`);
      execFileSync(
        "bash",
        ["-c", `gh api "repos/${work.repo}/tarball/main" | tar -xz -C "${posixDir}" --strip-components=1`],
        { stdio: "inherit" },
      );
    }
  }

  if (!existsSync(path.join(dir, "package.json"))) {
    throw new Error(`[works] ${work.slug}: не удалось получить исходники из ${work.repo}`);
  }

  return dir;
}

function ensureDependencies(dir) {
  if (existsSync(path.join(dir, "node_modules"))) return;
  console.log(`[works] ${path.basename(dir)}: устанавливаю зависимости`);
  const hasLock = existsSync(path.join(dir, "package-lock.json"));
  run(npm, [hasLock ? "ci" : "install", "--no-audit", "--no-fund"], { cwd: dir });
}

function collectRoutes(dir, prefix = "") {
  const routes = [];

  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);

    if (statSync(full).isDirectory()) {
      if (entry === "_next" || entry === "assets" || entry === "images") continue;
      routes.push(...collectRoutes(full, `${prefix}/${entry}`));
      continue;
    }

    if (!entry.endsWith(".html") || entry === "404.html") continue;
    routes.push(entry === "index.html" ? prefix : `${prefix}/${entry.slice(0, -5)}`);
  }

  return routes.sort();
}

/** Next.js: output: "export" с basePath, как в конфиге каждой витрины. */
function buildNext(appDir, slug) {
  // output: export не поддерживает Route Handlers и динамические sitemap/robots.
  // На время сборки убираем их из приложения, затем возвращаем на место.
  const parkedDir = path.join(appDir, ".works-parked");
  const parked = [];
  for (const rel of ["src/app/api", "src/app/sitemap.ts", "src/app/robots.ts"]) {
    const from = path.join(appDir, rel);
    if (!existsSync(from)) continue;
    const to = path.join(parkedDir, rel);
    mkdirSync(path.dirname(to), { recursive: true });
    renameSync(from, to);
    parked.push({ from, to });
  }

  try {
    run(npm, ["run", "build"], {
      cwd: appDir,
      env: {
        ...process.env,
        WORKS_EXPORT: "1",
        WORKS_BASE_PATH: `/works/${slug}`,
        // Публичный вариант нужен next/image в клиентских компонентах:
        // при export он не добавляет basePath к путям картинок.
        NEXT_PUBLIC_WORKS_BASE_PATH: `/works/${slug}`,
        WORKS_SITE_ORIGIN: "https://ada-ai.ru",
        NEXT_PUBLIC_STATIC_DEMO: "1",
      },
    });
  } finally {
    for (const { from, to } of parked) renameSync(to, from);
    rmSync(parkedDir, { recursive: true, force: true });
  }

  return path.join(appDir, "out");
}

/** Vite: base под /works/<slug>/ и сборка в dist (Book-cafe — dist/client). */
function buildVite(appDir, slug) {
  run(npx, ["vite", "build", `--base=/works/${slug}/`], { cwd: appDir });
}

/**
 * В Vite-витринах картинки из public/ прописаны абсолютными путями (/images/…).
 * При монтировании в подкаталог их нужно переписать на /works/<slug>/images/.
 */
function rewritePublicAssets(outDir, slug) {
  const prefix = `/works/${slug}/images/`;

  const walk = (dir) => {
    for (const entry of readdirSync(dir)) {
      const full = path.join(dir, entry);
      if (statSync(full).isDirectory()) {
        walk(full);
        continue;
      }
      if (!/\.(html|js|css)$/.test(entry)) continue;

      const text = readFileSync(full, "utf8");
      if (text.includes(prefix)) continue;

      // Минификатор оставляет пути в двойных, одинарных и обратных кавычках.
      const patched = text.replace(/(["'`(])\/images\//g, (_match, quote) => `${quote}${prefix}`);

      if (patched !== text) writeFileSync(full, patched, "utf8");
    }
  };

  walk(outDir);
}

const allRoutes = {};
const coversDir = path.join(root, "frontend", "public", "works-covers");
mkdirSync(coversDir, { recursive: true });

for (const work of works) {
  if (only.length && !only.includes(work.slug)) continue;
  const appDir = fetchSource(work);
  ensureDependencies(appDir);

  console.log(`\n[works] ${work.slug}: статическая сборка для /works/${work.slug}`);
  const outDir =
    work.kind === "vite" ? path.join(appDir, work.out ?? "dist") : buildNext(appDir, work.slug);

  if (work.kind === "vite") buildVite(appDir, work.slug);

  if (!existsSync(outDir)) throw new Error(`[works] нет каталога ${outDir}`);
  if (!existsSync(path.join(outDir, "index.html"))) {
    throw new Error(`[works] ${work.slug}: индексная страница не собралась`);
  }

  // Только для витрин с абсолютными путями в коде: где картинки уже резолвятся
  // через import.meta.env.BASE_URL, повторный префикс сломает их.
  if (work.kind === "vite" && work.rewriteAssets) rewritePublicAssets(outDir, work.slug);

  const targetDir = path.join(root, "frontend", "public", "works", work.slug);
  rmSync(targetDir, { recursive: true, force: true });
  mkdirSync(path.dirname(targetDir), { recursive: true });
  cpSync(outDir, targetDir, { recursive: true });

  if (work.cover) {
    const coverFile = path.join(appDir, work.cover);
    if (existsSync(coverFile)) {
      cpSync(coverFile, path.join(coversDir, `${work.slug}.jpg`));
    } else {
      console.warn(`[works] ${work.slug}: нет обложки ${work.cover}, оставляю прежнюю`);
    }
  }

  allRoutes[work.slug] = collectRoutes(targetDir);
  console.log(`[works] ${work.slug}: ${allRoutes[work.slug].length} страниц(ы) скопировано`);
}

// При выборочной сборке маршруты остальных витрин сохраняем как были.
const routesFile = path.join(root, "frontend", "works-routes.json");
const previousRoutes = only.length && existsSync(routesFile) ? JSON.parse(readFileSync(routesFile, "utf8")) : {};
writeFileSync(
  routesFile,
  `${JSON.stringify({ ...previousRoutes, ...allRoutes }, null, 2)}\n`,
  "utf8",
);

console.log("\n[works] готово, маршруты записаны в frontend/works-routes.json");
