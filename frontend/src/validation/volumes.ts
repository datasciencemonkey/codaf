/** The two volumes a validation needs, and the statements that make them (#379). */
export interface VolumeNames {
  catalog: string;
  schema: string;
  uploads: string;
  outbox: string;
}

export const DEFAULT_NAMES: VolumeNames = { catalog: "", schema: "", uploads: "partyfact_uploads", outbox: "partyfact_outbox" };

const NAME = /^[A-Za-z0-9_-]{1,255}$/;

export const nameProblem = (name: string) => (name !== "" && !NAME.test(name) ? "Use letters, digits, dashes and underscores." : null);

export const namesReady = (n: VolumeNames) =>
  Object.values(n).every((name) => NAME.test(name)) && n.uploads.toLowerCase() !== n.outbox.toLowerCase();

export const volumePaths = (n: VolumeNames) => ({
  private_volume: `/Volumes/${n.catalog}/${n.schema}/${n.uploads}`,
  outbox_volume: `/Volumes/${n.catalog}/${n.schema}/${n.outbox}`,
});

/** Both names stay in backticks: a dash is allowed in a name, but not in a bare one. */
export function createStatements(n: VolumeNames): string {
  const [catalog, schema] = [n.catalog || "<catalog>", n.schema || "<schema>"];
  return [n.uploads, n.outbox].map((volume) => `CREATE VOLUME IF NOT EXISTS \`${catalog}\`.\`${schema}\`.\`${volume}\`;`).join("\n");
}

/** The names in two saved paths, when both share a catalog and schema; else null. */
export function namesOf(privateVolume: string | null, outboxVolume: string | null): VolumeNames | null {
  const [, , c1, s1, uploads] = (privateVolume ?? "").split("/");
  const [, , c2, s2, outbox] = (outboxVolume ?? "").split("/");
  return uploads && outbox && c1 === c2 && s1 === s2 ? { catalog: c1, schema: s1, uploads, outbox } : null;
}
