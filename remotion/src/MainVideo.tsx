import React from "react";
import { AbsoluteFill, Audio, Sequence, staticFile, useCurrentFrame } from "remotion";
import { ChapterCard } from "./components/ChapterCard";
import { ElevationLayer } from "./components/ElevationLayer";
import { MapLayer } from "./components/MapLayer";
import { MeshAndChart } from "./components/MeshAndChart";
import { NumericCounter } from "./components/NumericCounter";
import { PhotoOverlay } from "./components/PhotoOverlay";
import { RouteAnimation } from "./components/RouteAnimation";
import { TelopSubtitle } from "./components/TelopSubtitle";
import { TimelineBand } from "./components/TimelineBand";
import { TOCHI_THEME } from "./theme";
import { DocumentaryProps, ImageCredit, ProjectedSceneGeo, SceneTiming, ScriptScene } from "./types";

interface SceneViewProps {
  scene: ScriptScene;
  timing: SceneTiming;
  mapData: DocumentaryProps["mapData"];
  sceneGeo?: ProjectedSceneGeo;
  imageCredit?: ImageCredit;
  assetBase: string;
}

const ComparisonSplitPanel: React.FC<{ scene: ScriptScene }> = ({ scene }) => {
  const events = scene.visual_spec.timeline_events;
  const items = scene.visual_spec.chart_data.items;
  const leftTitle = events[0]?.year || items[0]?.label || "Before / 地形の制約";
  const leftBody =
    events[0]?.detail ||
    (items[0] ? `${items[0].value.toLocaleString()} ${scene.visual_spec.chart_data.unit}` : scene.visual_spec.callout_label);
  const rightTitle = events[1]?.year || items[1]?.label || "After / 転換の結果";
  const rightBody =
    events[1]?.detail ||
    (items[1]
      ? `${items[1].value.toLocaleString()} ${scene.visual_spec.chart_data.unit}`
      : scene.subtitle_lines.join(" ") || scene.visual_spec.callout_value);

  return (
    <div
      style={{
        position: "absolute",
        left: 72,
        right: 72,
        top: 255,
        bottom: 215,
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: 28,
        fontFamily: TOCHI_THEME.fontFamily,
        zIndex: 15,
      }}
    >
      <div
        style={{
          flex: 1,
          height: "100%",
          backgroundColor: "rgba(15, 23, 42, 0.92)",
          border: `3px solid ${TOCHI_THEME.textWhite}`,
          borderRadius: 18,
          padding: "32px 36px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
        }}
      >
        <div
          style={{
            display: "inline-block",
            alignSelf: "flex-start",
            backgroundColor: "#0F172A",
            border: `2px solid ${TOCHI_THEME.textMuted}`,
            color: TOCHI_THEME.textWhite,
            fontSize: 28,
            fontWeight: 900,
            padding: "6px 20px",
            borderRadius: 10,
            marginBottom: 20,
          }}
        >
          {leftTitle}
        </div>
        <div style={{ fontSize: 32, fontWeight: 700, color: TOCHI_THEME.textWhite, lineHeight: 1.5 }}>
          {leftBody}
        </div>
      </div>

      <div
        style={{
          fontSize: 64,
          fontWeight: 900,
          color: TOCHI_THEME.accentYellow,
          textShadow: `0 0 18px ${TOCHI_THEME.highlightRed}`,
        }}
      >
        ➡
      </div>

      <div
        style={{
          flex: 1,
          height: "100%",
          backgroundColor: "rgba(15, 23, 42, 0.92)",
          border: `3px solid ${TOCHI_THEME.accentYellow}`,
          borderRadius: 18,
          padding: "32px 36px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
        }}
      >
        <div
          style={{
            display: "inline-block",
            alignSelf: "flex-start",
            backgroundColor: TOCHI_THEME.accentYellow,
            color: "#0F172A",
            fontSize: 28,
            fontWeight: 900,
            padding: "6px 20px",
            borderRadius: 10,
            marginBottom: 20,
          }}
        >
          {rightTitle}
        </div>
        <div style={{ fontSize: 32, fontWeight: 700, color: TOCHI_THEME.textWhite, lineHeight: 1.5 }}>
          {rightBody}
        </div>
      </div>
    </div>
  );
};

const SummaryCardPanel: React.FC<{ scene: ScriptScene }> = ({ scene }) => {
  return (
    <div
      style={{
        position: "absolute",
        left: 96,
        right: 96,
        top: 255,
        bottom: 220,
        backgroundColor: "rgba(11, 22, 34, 0.92)",
        border: `2px solid ${TOCHI_THEME.accentYellow}`,
        borderRadius: 20,
        padding: "38px 52px",
        fontFamily: TOCHI_THEME.fontFamily,
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        gap: 20,
        zIndex: 15,
      }}
    >
      <div style={{ fontSize: 26, fontWeight: 800, color: TOCHI_THEME.accentYellow }}>
        {scene.chapter_title || "まとめ・検証ポイント"}
      </div>
      <div style={{ fontSize: 36, fontWeight: 800, color: TOCHI_THEME.textWhite, lineHeight: 1.55 }}>
        {scene.narration}
      </div>
      {scene.visual_spec.timeline_events.length > 0 ? (
        <div style={{ display: "flex", gap: 14, flexWrap: "wrap", marginTop: 8 }}>
          {scene.visual_spec.timeline_events.map((ev, i) => (
            <div
              key={i}
              style={{
                backgroundColor: "rgba(30, 41, 59, 0.95)",
                border: "1px solid rgba(148, 163, 184, 0.35)",
                borderRadius: 10,
                padding: "10px 18px",
                fontSize: 21,
                color: TOCHI_THEME.textMuted,
              }}
            >
              <strong style={{ color: TOCHI_THEME.accentYellow }}>{ev.year}</strong> {ev.title}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
};

const SceneView: React.FC<SceneViewProps> = ({
  scene,
  timing,
  mapData,
  sceneGeo,
  imageCredit,
  assetBase,
}) => {
  const frame = useCurrentFrame();
  const cardFrames = timing.show_chapter_card ? timing.chapter_card_frames : 0;
  const inChapterCard = cardFrames > 0 && frame < cardFrames;
  const vspec = scene.visual_spec;
  const hasOverlayPanel =
    scene.visual_type === "mesh_chart" ||
    scene.visual_type === "timeline" ||
    scene.visual_type === "comparison_split" ||
    scene.visual_type === "summary_card";

  const activeMapCredit =
    scene.visual_type === "photo_archive" && imageCredit?.attribution_text
      ? `${vspec.map_credit} / ${imageCredit.attribution_text}`
      : vspec.map_credit;

  return (
    <AbsoluteFill style={{ backgroundColor: TOCHI_THEME.bgDeep }}>
      {/* Narration audio starts right after chapter title card */}
      {timing.audio_file ? (
        <Sequence from={cardFrames} durationInFrames={Math.max(1, timing.duration_frames - cardFrames)}>
          <Audio src={staticFile(`${assetBase}/${timing.audio_file}`)} />
        </Sequence>
      ) : null}

      {inChapterCard ? (
        <ChapterCard
          chapterNo={scene.chapter_no}
          title={scene.chapter_title}
          subtitle={scene.chapter_subtitle}
        />
      ) : (
        <Sequence from={cardFrames} durationInFrames={Math.max(1, timing.duration_frames - cardFrames)}>
          <AbsoluteFill>
            <MapLayer
              mapData={mapData}
              sceneGeo={sceneGeo}
              highlightRegionName={vspec.highlight_region_name}
              assetBase={assetBase}
              durationFrames={Math.max(1, timing.duration_frames - cardFrames)}
              dimForOverlay={hasOverlayPanel}
            >
              {sceneGeo?.routes ? (
                <RouteAnimation
                  routes={sceneGeo.routes}
                  durationFrames={Math.max(1, timing.duration_frames - cardFrames)}
                />
              ) : null}
            </MapLayer>

            <ElevationLayer visible={scene.visual_type === "map_elevation"} />

            {scene.visual_type === "mesh_chart" ? (
              <MeshAndChart chartData={vspec.chart_data} sourceCitation={vspec.source_citation} />
            ) : null}

            {scene.visual_type === "timeline" ? (
              <TimelineBand events={vspec.timeline_events} />
            ) : null}

            {scene.visual_type === "photo_archive" ? (
              <PhotoOverlay
                credit={imageCredit}
                caption={vspec.image_caption}
                assetBase={assetBase}
                durationFrames={Math.max(1, timing.duration_frames - cardFrames)}
              />
            ) : null}

            {scene.visual_type === "comparison_split" ? (
              <ComparisonSplitPanel scene={scene} />
            ) : null}

            {scene.visual_type === "summary_card" ? <SummaryCardPanel scene={scene} /> : null}

            <NumericCounter
              headline={vspec.headline}
              calloutValue={vspec.callout_value}
              calloutLabel={vspec.callout_label}
              counter={vspec.counter}
            />
          </AbsoluteFill>
        </Sequence>
      )}

      {/* Scene-relative subtitle and source badges */}
      {!inChapterCard ? (
        <TelopSubtitle
          chunks={timing.subtitle_chunks}
          sourceCitation={vspec.source_citation}
          mapCredit={activeMapCredit}
        />
      ) : null}
    </AbsoluteFill>
  );
};

export const MainVideo: React.FC<DocumentaryProps> = ({
  script,
  timings,
  mapData,
  credits,
  assetBase,
}) => {
  const sceneMap = new Map<string, ScriptScene>();
  for (const sc of script.scenes) {
    sceneMap.set(sc.scene_id, sc);
  }
  const creditMap = new Map<string, ImageCredit>();
  for (const img of credits.images) {
    creditMap.set(img.scene_id, img);
  }

  return (
    <AbsoluteFill style={{ backgroundColor: TOCHI_THEME.bgDeep }}>
      {timings.scenes.map((timing) => {
        const scene = sceneMap.get(timing.scene_id);
        if (!scene) return null;
        return (
          <Sequence
            key={timing.scene_id}
            from={timing.start_frame}
            durationInFrames={timing.duration_frames}
          >
            <SceneView
              scene={scene}
              timing={timing}
              mapData={mapData}
              sceneGeo={mapData.scenes[timing.scene_id]}
              imageCredit={creditMap.get(timing.scene_id)}
              assetBase={assetBase}
            />
          </Sequence>
        );
      })}
    </AbsoluteFill>
  );
};
