// Decide what to fetch for each company: key pages from its own site (only where robots.txt
// allows it) plus a Google News RSS query. Fetching happens in the next node, which is
// batched and rate-limited.
const request = $('Webhook').first().json.body;
const USER_AGENT = 'PackIntelResearchBot/0.1 (competitive-analysis proof of concept)';
const MAX_PAGES_PER_SITE = 7; // homepage + up to 6 key pages
const KEY_PAGES = [
  /pric|plans/i, /feature|product|platform/i, /solution|use-case|industr/i,
  /customer|case-stud|testimonial/i, /about|company|why/i, /-vs-|\/vs|compar|alternative/i,
];
const FALLBACK_PATHS = ['/pricing', '/features', '/about'];
const http = this.helpers.httpRequest.bind(this.helpers);

// The Code-node sandbox has no URL class, so parse the few parts we need by hand.
function parseUrl(input, base) {
  let href = String(input).trim();
  if (base && href.startsWith('//')) href = `${base.protocol}${href}`;
  else if (base && href.startsWith('/')) href = base.origin + href;
  else if (base && !/^[a-z]+:/i.test(href)) return null; // page-relative links: not needed here
  const match = href.match(/^(https?:)\/\/([^/?#:]+)(:\d+)?([^?#]*)/i);
  if (!match) return null;
  const [, protocol, hostname, port = '', pathname] = match;
  const origin = `${protocol.toLowerCase()}//${hostname.toLowerCase()}${port}`;
  return { protocol: protocol.toLowerCase(), hostname: hostname.toLowerCase(), origin, pathname: pathname || '/', href: origin + (pathname || '/') };
}

async function get(url, attempts = 2) {
  let result;
  for (let attempt = 1; attempt <= attempts; attempt++) {
    try {
      result = await http({
        url, headers: { 'User-Agent': USER_AGENT }, timeout: 15000,
        returnFullResponse: true, ignoreHttpStatusErrors: true, json: false,
      });
    } catch (error) {
      result = { statusCode: 0, body: '', error: error.message };
    }
    if (result.statusCode > 0 && result.statusCode < 500) break; // retry only network/5xx errors
  }
  return result;
}

// Minimal robots.txt support (RFC 9309): groups for `*` or our bot; `*` and `$` wildcards;
// the longest matching rule wins and Allow wins ties.
function parseRobots(text) {
  const rules = [];
  let applies = false;
  let readingAgents = false;
  for (const raw of String(text).split(/\r?\n/)) {
    const line = raw.split('#')[0].trim();
    const sep = line.indexOf(':');
    if (sep < 0) continue;
    const key = line.slice(0, sep).trim().toLowerCase();
    const value = line.slice(sep + 1).trim();
    if (key === 'user-agent') {
      if (!readingAgents) applies = false;
      readingAgents = true;
      if (value === '*' || /packintel/i.test(value)) applies = true;
      continue;
    }
    readingAgents = false;
    if (applies && (key === 'allow' || key === 'disallow') && value) {
      const pattern = value.split('*').map((part) => part.replace(/[.+?^${}()|[\]\\]/g, '\\$&')).join('.*');
      const anchored = pattern.endsWith('\\$') ? `${pattern.slice(0, -2)}$` : pattern;
      rules.push({ allow: key === 'allow', length: value.length, regex: new RegExp(`^${anchored}`) });
    }
  }
  return rules;
}

function isAllowed(rules, path) {
  let best = null;
  for (const rule of rules) {
    if (!rule.regex.test(path)) continue;
    if (!best || rule.length > best.length || (rule.length === best.length && rule.allow)) {
      best = rule;
    }
  }
  return best ? best.allow : true;
}

function sameSite(a, b) {
  return a.hostname.replace(/^www\./, '') === b.hostname.replace(/^www\./, '');
}

function pickKeyPages(html, base) {
  const found = new Map(); // pattern index -> url
  for (const match of String(html).matchAll(/href\s*=\s*["']([^"'#]+)["']/gi)) {
    const url = parseUrl(match[1], base);
    if (!url || !sameSite(url, base)) continue;
    if (url.pathname === '/' || /\.(pdf|png|jpe?g|svg|zip)$/i.test(url.pathname)) continue;
    const index = KEY_PAGES.findIndex((re) => re.test(url.pathname));
    const clean = url.origin + url.pathname.replace(/\/$/, '');
    if (index >= 0 && (!found.has(index) || clean.length < found.get(index).length)) {
      found.set(index, clean);
    }
  }
  return [...found.entries()].sort((a, b) => a[0] - b[0]).map(([, url]) => url);
}

const companies = [
  { ...request.company, role: 'customer' },
  ...request.competitors.map((c) => ({ ...c, role: 'competitor' })),
];

const items = [];
for (const company of companies) {
  const notes = [];
  const targets = [];

  if (company.website) {
    const base = parseUrl(company.website);
    const robots = await get(`${base.origin}/robots.txt`);
    // RFC 9309: a missing robots.txt (4xx) allows crawling; an unreachable one (5xx/network)
    // must be treated as a full disallow.
    const robotsUnreachable = robots.statusCode >= 500 || robots.statusCode === 0;
    const rules = robots.statusCode === 200 ? parseRobots(robots.body) : [];

    if (robotsUnreachable) {
      notes.push(`${company.name}: robots.txt unreachable (${robots.statusCode || robots.error}); site not fetched.`);
    } else if (isAllowed(rules, base.pathname)) {
      const home = await get(base.href);
      const found = home.statusCode === 200 ? pickKeyPages(home.body, base) : [];
      const candidates = found.map((url) => ({ url, guessed: false }));
      // Few links found (e.g. JavaScript-rendered navigation): also try common paths. Pricing
      // is always worth a guess when no pricing link was found (some sites only link /#pricing).
      const hasPricing = found.some((url) => KEY_PAGES[0].test(parseUrl(url).pathname));
      for (const path of FALLBACK_PATHS) {
        const url = base.origin + path;
        const wanted = found.length < 2 || (path === '/pricing' && !hasPricing);
        if (wanted && !found.includes(url)) candidates.push({ url, guessed: true });
      }
      targets.push({ url: base.href, guessed: false });
      for (const candidate of candidates) {
        const path = parseUrl(candidate.url).pathname;
        if (!isAllowed(rules, path)) {
          notes.push(`${company.name}: ${path} skipped (disallowed by robots.txt).`);
        } else if (targets.length < MAX_PAGES_PER_SITE) {
          targets.push(candidate);
        }
      }
    } else {
      notes.push(`${company.name}: site disallows crawling in robots.txt; not fetched.`);
    }
  } else {
    notes.push(`${company.name}: no website given; only the customer's description was used.`);
  }

  for (const target of targets) {
    items.push({ json: { company: company.name, role: company.role, kind: 'website', ...target, notes } });
  }
  const query = encodeURIComponent(`"${company.name}"`);
  items.push({
    json: {
      company: company.name, role: company.role, kind: 'news', guessed: false, notes,
      url: `https://news.google.com/rss/search?q=${query}&hl=en-US&gl=US&ceid=US:en`,
    },
  });
}
return items;
