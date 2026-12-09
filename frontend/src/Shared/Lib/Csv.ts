import { api, objectIdPath } from '@/Shared/Lib/Http';
import { downloadUrl, exportFilename } from '@/Shared/Lib/Utils';

export async function downloadVisits(
  linkId: string,
  alias: string,
): Promise<void> {
  const path = `/link/${objectIdPath(linkId)}/visits`;
  // HEAD surfaces auth errors as a toast; the download itself is native so the browser streams it to disk.
  await api(path, { method: 'HEAD' });
  downloadUrl(
    exportFilename(alias, 'visits', 'csv', linkId),
    `/api/core${path}`,
  );
}
