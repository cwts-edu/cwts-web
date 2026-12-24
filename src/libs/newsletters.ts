import { type CollectionEntry, getCollection, getEntry } from "astro:content";

export type NewsletterIssue = CollectionEntry<"newsletter-issues">;
export type NewsletterArticle = CollectionEntry<"newsletter-articles">;

export type PrimaryAuthorRole = "author" | "speaker";

export interface NewsletterPrimaryAuthor {
  name: string;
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
    entry: { name: string; title?: string; affiliation?: string };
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

async function getAllArticlesWithIssues(): Promise<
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
      return a.name.localeCompare(b.name);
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
