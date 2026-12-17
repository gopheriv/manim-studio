export type BrowserSession = {
  hosted: boolean;
  account: { id: string; username: string } | null;
  csrfToken: string | null;
  signupEnabled?: boolean;
};

/** One stored MP4 that counts against the account's storage; projectId is null for deleted projects and unsaved drafts. */
export type StoredRender = {
  id: string;
  projectId: string | null;
  projectName: string | null;
  sceneName: string | null;
  quality: string;
  createdAt: string;
  sizeBytes: number;
  artifactUrl: string;
};

export type AccountStorage = {
  usedBytes: number;
  assetBytes: number;
  renderBytes: number;
  /** Null outside hosted mode, where no quota applies. */
  limitBytes: number | null;
  renders: StoredRender[];
};
