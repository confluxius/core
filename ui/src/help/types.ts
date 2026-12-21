/** Shape of the help files the build emits (hilfe/de/*.json); shared by the build and the app. */
export interface HelpPage {
  title: string;
  html: string;
}

export interface HelpIndex {
  pages: Record<string, { title: string; anchors: string[] }>;
}
