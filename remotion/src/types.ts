export interface MarkerItem {
  name: string;
  lat: number;
  lon: number;
  kind: "city" | "port" | "station" | "castle" | "factory" | "mountain" | "peak";
  x?: number;
  y?: number;
}

export interface RoutePoint {
  lat: number;
  lon: number;
  x: number;
  y: number;
}

export interface RouteItem {
  label: string;
  kind: "rail" | "river" | "sea" | "road" | "border";
  mode_label: string;
  points?: RoutePoint[];
}

export interface ChartItem {
  label: string;
  value: number;
  highlight: boolean;
}

export interface ChartData {
  chart_type: "none" | "bar" | "line" | "mesh";
  title: string;
  unit: string;
  items: ChartItem[];
}

export interface TimelineEvent {
  year: string;
  title: string;
  detail: string;
  highlight: boolean;
}

export interface CounterConfig {
  enabled: boolean;
  start_value: number;
  end_value: number;
  prefix: string;
  suffix: string;
  decimals: number;
}

export interface SceneVisualSpec {
  headline: string;
  callout_value: string;
  callout_label: string;
  highlight_region_name: string;
  image_query: string;
  image_caption: string;
  source_citation: string;
  map_credit: string;
  markers: MarkerItem[];
  routes: unknown[];
  chart_data: ChartData;
  timeline_events: TimelineEvent[];
  counter: CounterConfig;
}

export type VisualType =
  | "chapter_card"
  | "map_elevation"
  | "map_route"
  | "mesh_chart"
  | "timeline"
  | "photo_archive"
  | "comparison_split"
  | "summary_card";

export interface ScriptScene {
  scene_id: string;
  chapter_no: number;
  chapter_title: string;
  show_chapter_card: boolean;
  chapter_subtitle: string;
  narration: string;
  subtitle_lines: string[];
  highlight_tokens: string[];
  visual_type: VisualType;
  visual_spec: SceneVisualSpec;
}

export interface ScriptData {
  video_title: string;
  theme_slug: string;
  target_place: string;
  map_center: {
    lat: number;
    lon: number;
    zoom: number;
  };
  scenes: ScriptScene[];
}

export interface SubtitleChunk {
  text: string;
  start_frame: number;
  end_frame: number;
  highlight_tokens: string[];
}

export interface SceneTiming {
  scene_id: string;
  chapter_no: number;
  show_chapter_card: boolean;
  chapter_card_frames: number;
  audio_file: string;
  audio_duration_sec: number;
  scene_duration_sec: number;
  start_frame: number;
  duration_frames: number;
  subtitle_chunks: SubtitleChunk[];
}

export interface TimingsData {
  fps: number;
  width: number;
  height: number;
  audio_backend: string;
  total_duration_sec: number;
  total_frames: number;
  scenes: SceneTiming[];
}

export interface MapIsland {
  name: string;
  points: [number, number][];
}

export interface ProjectedSceneGeo {
  markers: Array<{
    name: string;
    kind: MarkerItem["kind"];
    lat: number;
    lon: number;
    x: number;
    y: number;
  }>;
  routes: RouteItem[];
}

export interface MapData {
  width: number;
  height: number;
  map_center: {
    lat: number;
    lon: number;
    zoom: number;
  };
  gsi_backdrop: string;
  islands: MapIsland[];
  scenes: Record<string, ProjectedSceneGeo>;
}

export interface ImageCredit {
  scene_id: string;
  query: string;
  local_path: string;
  source_platform: string;
  title: string;
  page_url: string;
  download_url: string;
  author: string;
  license: string;
  attribution_text: string;
  status: string;
}

export interface CreditsData {
  generated_at: string;
  images: ImageCredit[];
  geo_sources: Array<{
    name: string;
    url: string;
    license: string;
    local_path: string;
    notes: string;
  }>;
}

export interface DocumentaryProps {
  script: ScriptData;
  timings: TimingsData;
  mapData: MapData;
  credits: CreditsData;
  assetBase: string;
}
