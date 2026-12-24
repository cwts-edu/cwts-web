import { type CollectionEntry, getCollection, getEntry } from "astro:content";

export type NewsletterIssue = CollectionEntry<"newsletter-issues">;
export type NewsletterArticle = CollectionEntry<"newsletter-articles">;

export type PrimaryAuthorRole = "author" | "speaker";

export interface NewsletterPrimaryAuthor {
  name: string;
  displayName?: string;
  slug: string;
  url: string;
  title?: string;
  affiliation?: string;
  role: PrimaryAuthorRole;
}

export interface NewsletterAuthorSummary {
  name: string;
  slug: string;
  url: string;
  title?: string;
  affiliation?: string;
  roles: PrimaryAuthorRole[];
  articleCount: number;
  latestIssueId: string;
}

export interface NewsletterArticleWithUrl extends NewsletterArticle {
  slug: string;
  url: string;
}

export interface NewsletterArticleWithIssue extends NewsletterArticleWithUrl {
  issue: NewsletterIssue;
}

export interface NewsletterYearGroup {
  year: number;
  issues: NewsletterIssue[];
}

export function getAuthorSlug(name: string): string {
  return name.trim().replace(/\s+/g, "-").toLowerCase();
}

export function getAuthorUrl(nameOrSlug: string): string {
  return `/zh/news-events/newsletter/authors/${encodeURIComponent(getAuthorSlug(nameOrSlug))}/`;
}

const AUTHOR_SUFFIX_TITLES = new Set([
  "牧師",
  "博士",
  "長老",
  "傳道",
  "弟兄",
  "姊妹",
  "師母",
  "老師",
  "女士",
  "先生",
  "PhD",
  "DMin",
]);

/**
 * Splits a slash-delimited title string into a position prefix (before the
 * name) and an honorific/degree suffix (after the name) for authentic Chinese
 * formatting, e.g. `院長/牧師/博士` -> `{ prefix: "院長", suffix: "牧師/博士" }`.
 */
export function splitAuthorTitle(title?: string): {
  prefix: string;
  suffix: string;
} {
  if (!title) return { prefix: "", suffix: "" };
  const parts = title
    .split("/")
    .map((p) => p.trim())
    .filter(Boolean);
  const prefixParts: string[] = [];
  const suffixParts: string[] = [];

  for (const part of parts) {
    if (AUTHOR_SUFFIX_TITLES.has(part)) {
      suffixParts.push(part);
    } else {
      prefixParts.push(part);
    }
  }

  return {
    prefix: prefixParts.join("/"),
    suffix: suffixParts.join("/"),
  };
}

/**
 * Formats an author/contributor as authentic plain text, preferring explicit
 * `displayName` (PDF-exact long form) when present, otherwise falling back to
 * `splitAuthorTitle` (e.g. `院長 蔡明謀 牧師/博士`, `Joey Fung PhD`, `Dr. Craig Ott`).
 */
export function formatAuthorText(entry: {
  name: string;
  displayName?: string;
  title?: string;
  affiliation?: string;
}): string {
  const custom = entry.displayName?.trim();
  if (custom) return custom;
  const { prefix, suffix } = splitAuthorTitle(entry.title);
  const isCjk = /[\u4e00-\u9fff]/.test(entry.name);
  if (!isCjk) {
    const core = [prefix, entry.name, suffix].filter(Boolean).join(" ");
    return entry.affiliation ? `${core}, ${entry.affiliation}` : core;
  }
  const lead = [entry.affiliation, prefix].filter(Boolean).join(" ");
  return [lead, entry.name, suffix].filter(Boolean).join(" ");
}

/**
 * Splits the formatted author string around `entry.name` so templates can
 * wrap only the short `name` in an anchor link while keeping surrounding
 * titles/degrees as plain text.
 */
export function splitAuthorLinkParts(entry: {
  name: string;
  displayName?: string;
  title?: string;
  affiliation?: string;
}): { before: string; name: string; after: string } {
  const full = formatAuthorText(entry);
  const idx = full.indexOf(entry.name);
  if (idx === -1) {
    return { before: "", name: entry.name, after: "" };
  }
  return {
    before: full.slice(0, idx),
    name: entry.name,
    after: full.slice(idx + entry.name.length),
  };
}

/**
 * Returns deduplicated primary authors for an article, combining `authors`
 * and `speakers` only (`translators` and `editors` are article-body metadata).
 */
export function getArticlePrimaryAuthors(
  article: NewsletterArticle
): NewsletterPrimaryAuthor[] {
  const result: NewsletterPrimaryAuthor[] = [];
  const seen = new Set<string>();

  const candidates: Array<{
    entry: {
      name: string;
      displayName?: string;
      title?: string;
      affiliation?: string;
    };
    role: PrimaryAuthorRole;
  }> = [
    ...(article.data.authors ?? []).map((entry) => ({
      entry,
      role: "author" as const,
    })),
    ...(article.data.speakers ?? []).map((entry) => ({
      entry,
      role: "speaker" as const,
    })),
  ];

  for (const { entry, role } of candidates) {
    const name = entry.name.trim();
    if (!name) continue;
    const slug = getAuthorSlug(name);
    if (seen.has(slug)) continue;
    seen.add(slug);
    result.push({
      name,
      displayName: entry.displayName,
      slug,
      url: getAuthorUrl(slug),
      title: entry.title,
      affiliation: entry.affiliation,
      role,
    });
  }

  return result;
}

export function getArticleSlug(article: NewsletterArticle): string {
  const parts = article.id.split("/");
  return parts[parts.length - 1];
}

export function getIssueUrl(issueId: string): string {
  return `/zh/news-events/newsletter/${issueId}/`;
}

export function getArticleUrl(article: NewsletterArticle): string {
  const issueId = article.data.issue.id;
  const slug = getArticleSlug(article);
  return `/zh/news-events/newsletter/${issueId}/${slug}/`;
}

/**
 * Returns all newsletter issues sorted by year descending,
 * and within each year by issueNumber ascending (e.g. A -> B -> C -> D).
 */
export async function getAllNewsletterIssues(): Promise<NewsletterIssue[]> {
  const issues = await getCollection("newsletter-issues");
  return issues.sort((a, b) => {
    if (b.data.year !== a.data.year) {
      return b.data.year - a.data.year;
    }
    return a.data.issueNumber - b.data.issueNumber;
  });
}

/**
 * Returns all unique newsletter years sorted descending (e.g. [2026, 2025, ..., 2017]).
 */
export async function getNewsletterYears(): Promise<number[]> {
  const issues = await getAllNewsletterIssues();
  return Array.from(new Set(issues.map((issue) => issue.data.year))).sort(
    (a, b) => b - a
  );
}

/**
 * Returns all issues for a specific year, ordered by issueNumber ascending.
 */
export async function getNewsletterIssuesForYear(
  year: number
): Promise<NewsletterIssue[]> {
  const issues = await getCollection(
    "newsletter-issues",
    (issue) => issue.data.year === year
  );
  return issues.sort((a, b) => a.data.issueNumber - b.data.issueNumber);
}

/**
 * Returns issues grouped by year (years descending, issues ordered within each year).
 */
export async function getNewsletterIssuesByYear(): Promise<
  NewsletterYearGroup[]
> {
  const issues = await getAllNewsletterIssues();
  const grouped = new Map<number, NewsletterIssue[]>();

  for (const issue of issues) {
    const list = grouped.get(issue.data.year) ?? [];
    list.push(issue);
    grouped.set(issue.data.year, list);
  }

  return Array.from(grouped.entries())
    .sort(([yearA], [yearB]) => yearB - yearA)
    .map(([year, yearIssues]) => ({
      year,
      issues: yearIssues.sort((a, b) => a.data.issueNumber - b.data.issueNumber),
    }));
}

/**
 * Returns a single newsletter issue by issueId (e.g. "2026C").
 */
export async function getNewsletterIssue(
  issueId: string
): Promise<NewsletterIssue | undefined> {
  return getEntry("newsletter-issues", issueId);
}

/**
 * Returns all articles for a given issueId, sorted by `order` ascending.
 */
export async function getNewsletterArticlesByIssue(
  issueId: string
): Promise<NewsletterArticleWithUrl[]> {
  const articles = await getCollection(
    "newsletter-articles",
    (article) => article.data.issue.id === issueId
  );
  return articles
    .sort((a, b) => a.data.order - b.data.order)
    .map((article) => ({
      ...article,
      slug: getArticleSlug(article),
      url: getArticleUrl(article),
    }));
}

function compareArticlesNewestFirst(
  a: NewsletterArticleWithIssue,
  b: NewsletterArticleWithIssue
): number {
  if (b.issue.data.year !== a.issue.data.year) {
    return b.issue.data.year - a.issue.data.year;
  }
  if (b.issue.data.issueNumber !== a.issue.data.issueNumber) {
    return b.issue.data.issueNumber - a.issue.data.issueNumber;
  }
  return a.data.order - b.data.order;
}

export function formatIssuePeriod(issueNumber: number): string {
  const labels = ["一", "二", "三", "四"];
  const numeral = labels[issueNumber - 1] ?? String(issueNumber);
  return `第${numeral}期`;
}

export function formatIssueLabel(year: number, issueNumber: number): string {
  return `${year} ${formatIssuePeriod(issueNumber)}`;
}

/**
 * Returns chronologically adjacent issues:
 * `prev` is the older issue, `next` is the newer issue.
 */
export async function getAdjacentIssues(issueId: string): Promise<{
  prev?: NewsletterIssue;
  next?: NewsletterIssue;
}> {
  const issues = await getAllNewsletterIssues();
  // Sort chronologically ascending (oldest -> newest)
  const chronological = [...issues].sort((a, b) => {
    if (a.data.year !== b.data.year) {
      return a.data.year - b.data.year;
    }
    return a.data.issueNumber - b.data.issueNumber;
  });

  const index = chronological.findIndex((issue) => issue.id === issueId);
  if (index === -1) return {};

  return {
    prev: index > 0 ? chronological[index - 1] : undefined,
    next: index < chronological.length - 1 ? chronological[index + 1] : undefined,
  };
}

export type RecommendedArticleReason =
  | "same-author"
  | "same-issue"
  | "latest-issue"
  | "recent";

export interface RecommendedArticle extends NewsletterArticleWithIssue {
  reason: RecommendedArticleReason;
}

function hashSeed(str: string): number {
  let h = 2166136261;
  for (let i = 0; i < str.length; i += 1) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function deterministicShuffle<T>(items: T[], seedStr: string): T[] {
  const result = [...items];
  let seed = hashSeed(seedStr) || 1;
  for (let i = result.length - 1; i > 0; i -= 1) {
    // xorshift32
    seed ^= seed << 13;
    seed ^= seed >>> 17;
    seed ^= seed << 5;
    const j = (seed >>> 0) % (i + 1);
    const tmp = result[i];
    result[i] = result[j];
    result[j] = tmp;
  }
  return result;
}

export async function getAllArticlesWithIssues(): Promise<
  NewsletterArticleWithIssue[]
> {
  const [issues, articles] = await Promise.all([
    getCollection("newsletter-issues"),
    getCollection("newsletter-articles"),
  ]);

  const issueMap = new Map<string, NewsletterIssue>(
    issues.map((issue) => [issue.id, issue])
  );

  const joined: NewsletterArticleWithIssue[] = [];
  for (const article of articles) {
    const issue = issueMap.get(article.data.issue.id);
    if (!issue) continue;
    joined.push({
      ...article,
      slug: getArticleSlug(article),
      url: getArticleUrl(article),
      issue,
    });
  }

  return joined.sort(compareArticlesNewestFirst);
}

/**
 * Returns up to `total` (default 6) recommended articles (`type === "article"`
 * only) evenly distributed across:
 *   1. `same-author`: other articles sharing a primary author (newest-first)
 *   2. `latest-issue`: articles from the latest issue (deterministically shuffled)
 *   3. `same-issue`: other articles from the same issue (deterministically shuffled)
 *
 * Excludes the current article and deduplicates across pools. Any unused
 * slots from a sparse pool are redistributed round-robin to the remaining
 * pools, then filled from recent articles if still under `total`.
 * Final output is ordered: same-author -> latest-issue -> same-issue -> recent.
 */
export async function getRecommendedArticles(
  article: NewsletterArticle,
  total = 6
): Promise<RecommendedArticle[]> {
  if (total <= 0) return [];

  const allEntries = await getAllArticlesWithIssues();
  const articlePool = allEntries.filter(
    (candidate) => candidate.data.type === "article"
  );
  if (articlePool.length === 0) return [];

  const currentId = article.id;
  const currentIssueId = article.data.issue.id;
  const latestIssueId = allEntries[0].issue.id;

  const authorSlugs = new Set(
    getArticlePrimaryAuthors(article).map((author) => author.slug)
  );

  const sameAuthorPool =
    authorSlugs.size > 0
      ? articlePool.filter(
          (candidate) =>
            candidate.id !== currentId &&
            getArticlePrimaryAuthors(candidate).some((author) =>
              authorSlugs.has(author.slug)
            )
        )
      : [];

  const latestIssuePool =
    currentIssueId === latestIssueId
      ? []
      : deterministicShuffle(
          articlePool.filter(
            (candidate) =>
              candidate.id !== currentId && candidate.issue.id === latestIssueId
          ),
          `${currentId}:latest-issue`
        );

  const sameIssuePool = deterministicShuffle(
    articlePool.filter(
      (candidate) =>
        candidate.id !== currentId && candidate.issue.id === currentIssueId
    ),
    `${currentId}:same-issue`
  );

  const pools: Array<{
    reason: RecommendedArticleReason;
    items: NewsletterArticleWithIssue[];
    cursor: number;
  }> = [
    { reason: "same-author", items: sameAuthorPool, cursor: 0 },
    ...(latestIssuePool.length > 0
      ? [
          {
            reason: "latest-issue" as const,
            items: latestIssuePool,
            cursor: 0,
          },
        ]
      : []),
    { reason: "same-issue", items: sameIssuePool, cursor: 0 },
  ];

  const usedIds = new Set<string>([currentId]);
  const selected: RecommendedArticle[] = [];

  const takeNextFrom = (pool: (typeof pools)[number]): boolean => {
    while (pool.cursor < pool.items.length) {
      const candidate = pool.items[pool.cursor];
      pool.cursor += 1;
      if (usedIds.has(candidate.id)) continue;
      usedIds.add(candidate.id);
      selected.push({ ...candidate, reason: pool.reason });
      return true;
    }
    return false;
  };

  // Distribute evenly across pools via round-robin picking
  let progress = true;
  while (selected.length < total && progress) {
    progress = false;
    for (const pool of pools) {
      if (selected.length >= total) break;
      if (takeNextFrom(pool)) {
        progress = true;
      }
    }
  }

  // Final fallback: fill from remaining recent articles if still under total
  if (selected.length < total) {
    for (const candidate of articlePool) {
      if (selected.length >= total) break;
      if (usedIds.has(candidate.id)) continue;
      usedIds.add(candidate.id);
      selected.push({
        ...candidate,
        reason:
          candidate.issue.id === currentIssueId
            ? "same-issue"
            : candidate.issue.id === latestIssueId
              ? "latest-issue"
              : "recent",
      });
    }
  }

  const reasonOrder: Record<RecommendedArticleReason, number> = {
    "same-author": 0,
    "latest-issue": 1,
    "same-issue": 2,
    recent: 3,
  };

  return selected.sort((a, b) => reasonOrder[a.reason] - reasonOrder[b.reason]);
}

/**
 * Returns all unique primary authors (`authors` + `speakers`) across all
 * newsletter issues, with latest title/affiliation/issue and article count.
 */
export async function getAllNewsletterAuthors(): Promise<
  NewsletterAuthorSummary[]
> {
  const articles = await getAllArticlesWithIssues();
  const bySlug = new Map<
    string,
    {
      name: string;
      slug: string;
      url: string;
      title?: string;
      affiliation?: string;
      roles: Set<PrimaryAuthorRole>;
      articleCount: number;
      latestIssueId: string;
    }
  >();

  for (const article of articles) {
    for (const author of getArticlePrimaryAuthors(article)) {
      const existing = bySlug.get(author.slug);
      if (!existing) {
        bySlug.set(author.slug, {
          name: author.name,
          slug: author.slug,
          url: author.url,
          title: author.title,
          affiliation: author.affiliation,
          roles: new Set([author.role]),
          articleCount: 1,
          latestIssueId: article.issue.id,
        });
      } else {
        existing.articleCount += 1;
        existing.roles.add(author.role);
        if (!existing.title && author.title) {
          existing.title = author.title;
        }
        if (!existing.affiliation && author.affiliation) {
          existing.affiliation = author.affiliation;
        }
      }
    }
  }

  return Array.from(bySlug.values())
    .map((entry) => ({
      name: entry.name,
      slug: entry.slug,
      url: entry.url,
      title: entry.title,
      affiliation: entry.affiliation,
      roles: Array.from(entry.roles),
      articleCount: entry.articleCount,
      latestIssueId: entry.latestIssueId,
    }))
    .sort((a, b) => {
      if (b.articleCount !== a.articleCount) {
        return b.articleCount - a.articleCount;
      }
      return a.name.localeCompare(b.name, "zh-Hant");
    });
}

/**
 * Returns all articles by a primary author (matched by name or slug),
 * sorted newest-first across all issues.
 */
export async function getNewsletterArticlesByAuthor(
  nameOrSlug: string
): Promise<NewsletterArticleWithIssue[]> {
  const targetSlug = getAuthorSlug(nameOrSlug);
  if (!targetSlug) return [];

  const articles = await getAllArticlesWithIssues();
  return articles.filter((article) =>
    getArticlePrimaryAuthors(article).some((author) => author.slug === targetSlug)
  );
}

/**
 * Returns recent articles across all issues sharing at least one primary
 * author with `article`, excluding `article` itself.
 */
export async function getRelatedArticlesByAuthor(
  article: NewsletterArticle,
  limit = 4
): Promise<NewsletterArticleWithIssue[]> {
  if (limit <= 0) return [];

  const authorSlugs = new Set(
    getArticlePrimaryAuthors(article).map((author) => author.slug)
  );
  if (authorSlugs.size === 0) return [];

  const articles = await getAllArticlesWithIssues();
  return articles
    .filter(
      (candidate) =>
        candidate.id !== article.id &&
        getArticlePrimaryAuthors(candidate).some((author) =>
          authorSlugs.has(author.slug)
        )
    )
    .slice(0, limit);
}
