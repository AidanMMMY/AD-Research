import editions from './releaseEditions.json';

// Prepend published editions to releaseEditions.json. Record each change once, without rolling older cards forward.
export type ReleaseEdition = {
  id: string;
  date: string;
  items: readonly { title: string; description: string; action: string; to: string }[];
};

export const [releaseNotes, ...releaseHistory] = editions satisfies readonly ReleaseEdition[];
