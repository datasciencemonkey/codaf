/**
 * The partner's product in a User-Agent pasted as the product sends it (#379), read by the same
 * rules as the log check. `Acme_Sync/1.2` and `SomeConnector/3.1 (Acme_Sync/1.2)` both name
 * `Acme_Sync`. Only the product is kept: a new release changes the version.
 */
export type UserAgent = { product: string } | { problem: string } | null;

const PRODUCT = /^(?=[A-Za-z0-9])([A-Za-z0-9.-]*[A-Za-z][A-Za-z0-9.-]*_[A-Za-z0-9._-]*[A-Za-z](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(?:\/[A-Za-z0-9][A-Za-z0-9.+_-]*)?$/;
/** What browsers, languages and drivers send for everyone. */
const GENERIC =
  /^(?:(?:py)?databricks.*|(?:mozilla|applewebkit|khtml|gecko|chrome|chromium|safari|firefox|python|pip|urllib3?|aiohttp|httpx|requests|curl|wget|java|jdbc|odbc|okhttp|apache-httpclient|armeria|go|go-http-client|node|node-fetch|nodejs|axios|undici|ruby|php|dotnet|postman|postmanruntime|simba|spark|pyspark|dbt|terraform|mlflow)(?:[^a-z0-9_][^_]*)?|python_(?:requests|httpx|urllib3?)|(?:local_)?spark_connect|x86_64(?:-.*)?|[a-z0-9_]+_(?:x86_64|amd64|arm64|aarch64))$/;

export function readUserAgent(pasted: string): UserAgent {
  const trim = (text: string) => text.replace(/^[\s"'`,;]+|[\s"'`,;]+$/g, "");
  const text = trim(trim(pasted).replace(/^["'`]?user-agent["'`]?\s*[:=]/i, ""));
  if (!text) return null;
  const words = text.slice(0, 2048).split(/[\s();,]+/).filter(Boolean).map((w) => w.replace(/^upstream\//, ""));
  const named = words.flatMap((w) => {
    const product = w.length <= 256 && !GENERIC.test(w.toLowerCase()) ? PRODUCT.exec(w)?.[1] : undefined;
    return product && product.length <= 128 ? [product] : [];
  });
  if (new Set(named.map((n) => n.toLowerCase())).size > 1) return { problem: "This names more than one product. Paste only yours, such as Acme_Sync/1.2." };
  if (named.length) return { product: named[0] };
  return {
    problem: GENERIC.test(words[0]?.toLowerCase() ?? "")
      ? "Every product on this driver sends this. Paste the one that names yours, such as Acme_Sync/1.2."
      : "It needs your company and your product with an underscore between them, then the version, such as Acme_Sync/1.2.",
  };
}
