/** A plain http article, hand-written for tests. Defuddle reads it without any site handler. */
export const ARTICLE_LINK = "http://news.test/story";

export const ARTICLE_PAGE = `<!doctype html><html><head><title>Recorded story</title></head><body><article><h1>Recorded story</h1><p>${"Recorded article sentence. ".repeat(40)}</p></article></body></html>`;
