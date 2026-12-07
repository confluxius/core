/** A device and the export targets as of one configuration version: a change of both is built
 * on one version, never on two. */
import { ApiError } from "../api/client";
import type { ExportsReply } from "../api/types";

/** Reads something with a version, and the targets; if the versions differ, both once more.
 * `exports` is null if the targets cannot be read or the versions keep differing. */
export async function readWithExports<T extends { revision: number | null }>(
  read: () => Promise<T>,
  readExports: () => Promise<ExportsReply>,
): Promise<{ details: T; exports: ExportsReply | null }> {
  for (let attempt = 1; ; attempt += 1) {
    const details = await read();
    let exports: ExportsReply;
    try {
      exports = await readExports();
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      return { details, exports: null };
    }
    if (exports.revision === details.revision) return { details, exports };
    if (attempt === 2) return { details, exports: null };
  }
}
