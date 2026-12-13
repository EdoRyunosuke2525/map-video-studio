import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  Img,
  interpolate,
  Sequence,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { AudioTrackLayer } from "./components/AudioTrackLayer";
import { ChapterCard } from "./components/ChapterCard";
import { buildChapterSpans, ChapterProgressBar } from "./components/ChapterProgressBar";
import { resolveSceneTransition, SceneTransitionIn } from "./components/SceneTransition";
import { ChoroplethRankingMap } from "./components/ChoroplethRankingMap";
import { CoastlineGlowMap } from "./components/CoastlineGlowMap";
import { DocumentArchiveView } from "./components/DocumentArchiveView";
import { Earth3DView } from "./components/Earth3DView";
import { ElevationLayer } from "./components/ElevationLayer";
import { EndCard } from "./components/EndCard";
import { HistoricalMapCompare } from "./components/HistoricalMapCompare";
import { HydrologicalMap } from "./components/HydrologicalMap";
import { IllustrationDiagramView } from "./components/IllustrationDiagramView";
import { LiteratureCard } from "./components/LiteratureCard";
import { MapLayer } from "./components/MapLayer";
import { MeshAndChart } from "./components/MeshAndChart";
import { NightLightMap } from "./components/NightLightMap";
import { NumericCounter } from "./components/NumericCounter";
import { RouteAnimation } from "./components/RouteAnimation";
import { TelopSubtitle } from "./components/TelopSubtitle";
import { TerrainProfileView } from "./components/TerrainProfileView";
import { TimelineBand } from "./components/TimelineBand";
import { VectorCompareMap } from "./components/VectorCompareMap";
import { useEnsureFontsLoaded } from "./fonts";
import { resolveBeatBadge } from "./utils/storyBeats";
import { fitTextToBox } from "./utils/textFit";
import { buildKeyPointCues } from "./utils/keyPoints";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "./theme";
import {
  DocumentaryProps,
  ImageCredit,
  ProjectedSceneGeo,
  EndCardConfig,
  SceneTiming,
  ScriptScene,
  SourcesData,
} from "./types";

export interface SceneViewProps {
  scene: ScriptScene;
  timing: SceneTiming;
  mapData: DocumentaryProps["mapData"];
  sceneGeo?: ProjectedSceneGeo;
  imageCredit?: ImageCredit;
  secondaryImageCredit?: ImageCredit;
  sources?: SourcesData;
  isLastScene: boolean;
  narrationVolume: number;
  assetBase: string;
  /**
   * Visual layer only (used by the vertical ShortVideo): no narration audio, chapter card,
   * subtitles, end credits or item badge — the Short supplies its own audio and captions.
   */
  visualOnly?: boolean;
  /** Texts for the channel end card shown in the trailing `timing.end_card_frames` of the last scene. */
  endCard?: Partial<EndCardConfig>;
}

const SPLIT_PANEL_GAP = 20;
const SPLIT_ARROW_WIDTH = 56;
const SPLIT_CARD_PAD_X = 28;

/**
 * Images that carry baked-in text (generated reference plates, schematic diagrams,
 * archival documents) must never be cropped by `object-fit: cover`, otherwise the
 * left/right edges of their headings are cut off when two cards sit side by side.
 */
const shouldContainImage = (credit?: ImageCredit): boolean => {
  if (!credit) return false;
  if (credit.status === "fallback_generated") return true;
  if (credit.media_kind === "illustration" || credit.media_kind === "archive") return true;
  return /\.svg$/i.test(credit.local_path || "");
};

const SplitCard: React.FC<{
  title: string;
  body: string;
  credit?: ImageCredit;
  assetBase: string;
  cardWidthPx: number;
  accent: boolean;
  /** Entry: -1 slides in from the left, +1 from the right; delay in frames. */
  enterFrom?: -1 | 1;
  enterDelay?: number;
  durationFrames?: number;
}> = ({ title, body, credit, assetBase, cardWidthPx, accent, enterFrom = -1, enterDelay = 0, durationFrames = 240 }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const enter = spring({ frame: frame - enterDelay, fps, config: { damping: 17, stiffness: 120 } });
  const photoZoom = interpolate(frame, [0, Math.max(60, durationFrames)], [1.0, 1.045], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const textWidth = Math.max(200, cardWidthPx - SPLIT_CARD_PAD_X * 2);
  // Title pill has its own 16px side padding + 2px border on each side.
  const titleFit = fitTextToBox(title, { maxWidthPx: textWidth - 36, maxLines: 2, maxFontPx: 26, minFontPx: 20 });
  const bodyFit = fitTextToBox(body, { maxWidthPx: textWidth, maxLines: 2, maxFontPx: 27, minFontPx: 20 });
  const contain = shouldContainImage(credit);
  const showBadge = Boolean(credit?.is_ai_generated || credit?.media_kind === "illustration");

  return (
    <div
      style={{
        width: cardWidthPx,
        minWidth: 0,
        height: "100%",
        backgroundColor: TOCHI_THEME.surfaceCard,
        border: accent ? `2.5px solid ${TOCHI_THEME.accentYellow}` : `2px solid ${TOCHI_THEME.surfaceBorder}`,
        borderRadius: 12,
        overflow: "hidden",
        display: "flex",
        flexDirection: "column",
        justifyContent: credit?.local_path ? "flex-start" : "center",
        boxSizing: "border-box",
        opacity: Math.min(1, enter * 1.4),
        transform: `translateX(${(1 - enter) * 90 * enterFrom}px)`,
        boxShadow: accent ? `0 0 ${Math.round(26 * enter)}px rgba(229, 179, 36, 0.35)` : undefined,
      }}
    >
      {credit?.local_path ? (
        <div
          style={{
            flex: 1,
            minHeight: 0,
            position: "relative",
            overflow: "hidden",
            backgroundColor: contain ? "#F5F3EE" : TOCHI_THEME.bgDeep,
            padding: contain ? 12 : 0,
            boxSizing: "border-box",
          }}
        >
          <Img
            src={staticFile(`${assetBase}/${credit.local_path}`)}
            style={{
              width: "100%",
              height: "100%",
              objectFit: contain ? "contain" : "cover",
              objectPosition: "center center",
              display: "block",
              transform: contain ? undefined : `scale(${photoZoom})`,
            }}
          />
          {showBadge ? (
            <div
              style={{
                position: "absolute",
                top: 14,
                right: 14,
                backgroundColor: TOCHI_THEME.inkPrimary,
                color: TOCHI_THEME.textWhite,
                border: `1.5px solid ${TOCHI_THEME.textWhite}`,
                borderRadius: 6,
                padding: "4px 14px",
                fontSize: FONT_SIZES.minCaption,
                fontWeight: TOCHI_THEME.weightBlack,
              }}
            >
              イメージ
            </div>
          ) : null}
        </div>
      ) : null}
      <div style={{ padding: `16px ${SPLIT_CARD_PAD_X}px 18px`, minWidth: 0, flexShrink: 0 }}>
        <div
          style={{
            display: "inline-block",
            maxWidth: "100%",
            boxSizing: "border-box",
            backgroundColor: accent ? TOCHI_THEME.accentYellow : TOCHI_THEME.bgDeep,
            border: accent ? "none" : `1.5px solid ${TOCHI_THEME.textMuted}`,
            color: accent ? TOCHI_THEME.inkPrimary : TOCHI_THEME.textWhite,
            fontSize: titleFit.fontSize,
            fontWeight: TOCHI_THEME.weightBlack,
            lineHeight: 1.3,
            padding: "5px 16px",
            borderRadius: 8,
            marginBottom: 8,
            overflowWrap: "anywhere",
            wordBreak: "break-word",
          }}
        >
          {titleFit.lines.map((ln, i) => (
            <div key={i}>{ln}</div>
          ))}
        </div>
        {bodyFit.lines.length ? (
          <div
            style={{
              fontSize: bodyFit.fontSize,
              fontWeight: TOCHI_THEME.weightBold,
              color: TOCHI_THEME.textWhite,
              lineHeight: 1.4,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
            }}
          >
            {bodyFit.lines.map((ln, i) => (
              <div key={i}>{ln}</div>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
};

const ComparisonSplitPanel: React.FC<{
  scene: ScriptScene;
  primaryCredit?: ImageCredit;
  secondaryCredit?: ImageCredit;
  assetBase: string;
  durationFrames: number;
}> = ({ scene, primaryCredit, secondaryCredit, assetBase, durationFrames }) => {
  const events = scene.visual_spec.timeline_events;
  const items = scene.visual_spec.chart_data.items;
  const leftTitle =
    scene.visual_spec.image_caption || events[0]?.year || items[0]?.label || "比較 A";
  const leftBody =
    events[0]?.detail ||
    (items[0]
      ? `${items[0].value.toLocaleString()} ${scene.visual_spec.chart_data.unit}`
      : scene.visual_spec.callout_label);
  const rightTitle =
    scene.visual_spec.secondary_image_caption || events[1]?.year || items[1]?.label || "比較 B";
  const rightBody =
    events[1]?.detail ||
    (items[1]
      ? `${items[1].value.toLocaleString()} ${scene.visual_spec.chart_data.unit}`
      : scene.visual_spec.callout_value);

  const panelWidth = SAFE_AREA.width - SAFE_AREA.marginX * 2;
  const cardWidthPx = Math.floor((panelWidth - SPLIT_ARROW_WIDTH - SPLIT_PANEL_GAP * 2) / 2);
  const frame = useCurrentFrame();
  // Left card → arrow → right card: the arrow "draws" the comparison once the left side is read.
  const arrowIn = interpolate(frame, [12, 24], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.back(1.6)),
  });
  const arrowNudge = 6 * Math.sin(Math.max(0, frame - 24) * 0.16);

  return (
    <div
      style={{
        position: "absolute",
        left: SAFE_AREA.marginX,
        right: SAFE_AREA.marginX,
        top: SAFE_AREA.topHeaderCompact,
        bottom: SAFE_AREA.bottomReserved,
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: SPLIT_PANEL_GAP,
        fontFamily: TOCHI_THEME.displayFontFamily,
        zIndex: 15,
      }}
    >
      <SplitCard
        title={leftTitle}
        body={leftBody || ""}
        credit={primaryCredit}
        assetBase={assetBase}
        cardWidthPx={cardWidthPx}
        accent={false}
        enterFrom={-1}
        enterDelay={0}
        durationFrames={durationFrames}
      />
      <div
        style={{
          width: SPLIT_ARROW_WIDTH,
          flexShrink: 0,
          textAlign: "center",
          fontSize: 52,
          fontWeight: TOCHI_THEME.weightBlack,
          color: TOCHI_THEME.accentYellow,
          opacity: arrowIn,
          transform: `translateX(${arrowNudge * arrowIn}px) scale(${0.4 + 0.6 * arrowIn})`,
          textShadow: "0 4px 14px rgba(0, 0, 0, 0.5)",
        }}
      >
        →
      </div>
      <SplitCard
        title={rightTitle}
        body={rightBody || ""}
        credit={secondaryCredit}
        assetBase={assetBase}
        cardWidthPx={cardWidthPx}
        accent
        enterFrom={1}
        enterDelay={20}
        durationFrames={durationFrames}
      />
    </div>
  );
};

// Restrained bottom thesis bar retained strictly for backwards compatibility with older runs
const SummaryCardPanel: React.FC<{ scene: ScriptScene }> = ({ scene }) => {
  const headline = scene.visual_spec.headline || scene.chapter_title || "結論";
  const thesis =
    scene.visual_spec.callout_label ||
    scene.visual_spec.timeline_events[0]?.title ||
    "";

  return (
    <div
      style={{
        position: "absolute",
        left: SAFE_AREA.marginX + 24,
        right: SAFE_AREA.marginX + 24,
        bottom: SAFE_AREA.bottomReserved,
        backgroundColor: TOCHI_THEME.surfaceCard,
        border: `2px solid ${TOCHI_THEME.accentYellow}`,
        borderLeft: `10px solid ${TOCHI_THEME.accentYellow}`,
        borderRadius: 10,
        padding: "20px 30px",
        fontFamily: TOCHI_THEME.displayFontFamily,
        zIndex: 15,
      }}
    >
      <div style={{ fontSize: 30, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.accentYellow }}>
        {headline}
      </div>
      {thesis ? (
        <div style={{ fontSize: 24, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.textWhite, marginTop: 6 }}>
          {thesis}
        </div>
      ) : null}
    </div>
  );
};

const EndCreditsOverlay: React.FC<{ sources?: SourcesData }> = ({ sources }) => {
  const allSources = sources?.sources ?? [];
  const primaryDocs = allSources.filter((s) =>
    ["primary_document", "statistics", "local_history", "academic_paper"].includes(s.category)
  );
  const archival = allSources.filter((s) =>
    ["archival_photo", "ai_illustration"].includes(s.category)
  );
  const maps = allSources.filter((s) =>
    ["modern_map", "aerial_photo", "historical_map"].includes(s.category)
  );
  const items = [
    ...primaryDocs.slice(0, 5),
    ...archival.slice(0, 3),
    ...maps.slice(0, 2),
  ].slice(0, 10);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: TOCHI_THEME.bgDeep,
        fontFamily: TOCHI_THEME.displayFontFamily,
        padding: "56px 96px",
        justifyContent: "space-between",
        zIndex: 45,
      }}
    >
      <div>
        <div
          style={{
            width: 72,
            height: 6,
            backgroundColor: TOCHI_THEME.accentYellow,
            borderRadius: 3,
            marginBottom: 14,
          }}
        />
        <div style={{ fontSize: 44, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.textWhite, marginBottom: 8 }}>
          主な出典・参考文献・図版クレジット
        </div>
        <div style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightMedium, fontFamily: TOCHI_THEME.fontFamily, color: TOCHI_THEME.textMuted, marginBottom: 24 }}>
          詳細は動画概要欄に全件記録しています
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "14px 32px" }}>
          {items.map((src) => (
            <div
              key={src.source_id}
              style={{
                backgroundColor: TOCHI_THEME.bgSlate,
                border: `1.5px solid ${TOCHI_THEME.surfaceBorder}`,
                borderRadius: 10,
                padding: "14px 20px",
              }}
            >
              <div style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.accentYellow }}>
                {src.publisher_or_institution} {src.year ? `(${src.year})` : ""}
              </div>
              <div style={{ fontSize: 22, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.textWhite, marginTop: 4 }}>
                {src.title}
              </div>
              <div style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightMedium, fontFamily: TOCHI_THEME.fontFamily, color: TOCHI_THEME.textMuted, marginTop: 4 }}>
                {src.license}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div style={{ fontSize: 34, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.accentYellow, textAlign: "right" }}>
        地図と歴史を重ねると、街の姿が見えてくる。
      </div>
    </AbsoluteFill>
  );
};

export const SceneView: React.FC<SceneViewProps> = ({
  scene,
  timing,
  mapData,
  sceneGeo,
  imageCredit,
  secondaryImageCredit,
  sources,
  isLastScene,
  narrationVolume,
  assetBase,
  visualOnly = false,
  endCard,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const cardFrames = timing.show_chapter_card && !visualOnly ? timing.chapter_card_frames : 0;
  const narrationOffset = visualOnly ? 0 : (timing.narration_offset_frames ?? cardFrames);
  const inChapterCard = cardFrames > 0 && frame < cardFrames;
  const vspec = scene.visual_spec;
  const contentFrames = Math.max(1, timing.duration_frames - cardFrames);
  const narrationFrames = Math.max(1, timing.duration_frames - narrationOffset);
  const audioEndThreshold = narrationOffset + Math.ceil(timing.audio_duration_sec * fps) + 18;
  // Timeline tail of the last scene: [narration] → [source credits] → [channel end card].
  const endCardFrames = !visualOnly && isLastScene ? Math.max(0, timing.end_card_frames ?? 0) : 0;
  const framesLeft = timing.duration_frames - frame;
  const showEndCard = endCardFrames > 0 && framesLeft <= endCardFrames;
  const showEndCredits =
    !visualOnly && isLastScene && !showEndCard && frame >= audioEndThreshold && framesLeft - endCardFrames <= 145;

  const isMapBar =
    scene.visual_type === "mesh_chart" && vspec.chart_data?.chart_type === "map_bar";
  const hasOverlayPanel =
    (scene.visual_type === "mesh_chart" && !isMapBar) ||
    scene.visual_type === "timeline" ||
    scene.visual_type === "literature_quote" ||
    scene.visual_type === "illustration_diagram" ||
    scene.visual_type === "comparison_split" ||
    scene.visual_type === "summary_card";

  const linkedSource = (sources?.sources ?? []).find(
    (src) =>
      src.scene_ids.includes(scene.scene_id) ||
      (vspec.literature_card?.source_title && src.title === vspec.literature_card.source_title)
  );

  const extraCredits: string[] = [];
  if (scene.visual_type === "literature_quote") {
    const litCredit =
      vspec.literature_card?.citation_text ||
      linkedSource?.citation_text ||
      vspec.source_citation;
    if (litCredit) extraCredits.push(litCredit);
    if (imageCredit?.attribution_text) extraCredits.push(imageCredit.attribution_text);
  } else if (scene.visual_type === "illustration_diagram") {
    if (imageCredit?.attribution_text) {
      extraCredits.push(imageCredit.attribution_text);
    } else if (vspec.map_credit) {
      extraCredits.push(vspec.map_credit);
    }
  } else {
    if (sceneGeo?.backdrop_credit) extraCredits.push(sceneGeo.backdrop_credit);
    else if (vspec.map_credit) extraCredits.push(vspec.map_credit);
    if (
      (scene.visual_type === "photo_archive" ||
        scene.visual_type === "document_archive" ||
        scene.visual_type === "comparison_split") &&
      imageCredit?.attribution_text
    ) {
      extraCredits.push(imageCredit.attribution_text);
    }
  }
  const activeMapCredit = extraCredits.join(" / ");
  const leftSourceCitation =
    scene.visual_type === "literature_quote" && activeMapCredit
      ? ""
      : vspec.source_citation;
  const hideNumericHeader =
    scene.visual_type === "timeline" ||
    scene.visual_type === "literature_quote" ||
    scene.visual_type === "map_coastline_glow" ||
    scene.visual_type === "map_vector_compare" ||
    scene.visual_type === "map_hydrology" ||
    scene.visual_type === "map_choropleth" ||
    scene.visual_type === "map_night_lights";
  const compactNumericHeader =
    scene.visual_type === "mesh_chart" ||
    scene.visual_type === "comparison_split" ||
    scene.visual_type === "photo_archive" ||
    scene.visual_type === "document_archive" ||
    scene.visual_type === "map_historical_compare" ||
    scene.visual_type === "illustration_diagram" ||
    scene.visual_type === "terrain_profile";
  const isLightHeader = scene.visual_type === "illustration_diagram";
  const transitionType = visualOnly
    ? "none"
    : resolveSceneTransition({
        requested: vspec.transition,
        visualType: scene.visual_type,
        storyBeat: scene.story_beat,
        afterChapterCard: cardFrames > 0,
      });
  const beatBadge = visualOnly ? "" : resolveBeatBadge(vspec.beat_badge, scene.story_beat);

  return (
    <AbsoluteFill style={{ backgroundColor: TOCHI_THEME.bgDeep }}>
      {timing.audio_file && !visualOnly ? (
        <Sequence from={narrationOffset} durationInFrames={narrationFrames}>
          <Audio src={staticFile(`${assetBase}/${timing.audio_file}`)} volume={narrationVolume} />
        </Sequence>
      ) : null}

      {inChapterCard ? (
        <ChapterCard
          chapterNo={scene.chapter_no}
          title={scene.chapter_title}
          subtitle={scene.chapter_subtitle}
          itemIndex={scene.item_index}
          itemTotal={scene.item_total}
          itemLabel={scene.item_label}
        />
      ) : showEndCard ? (
        <Sequence from={timing.duration_frames - endCardFrames} durationInFrames={endCardFrames}>
          <EndCard config={endCard} />
        </Sequence>
      ) : showEndCredits ? (
        <EndCreditsOverlay sources={sources} />
      ) : (
        <Sequence from={cardFrames} durationInFrames={contentFrames}>
          <SceneTransitionIn type={transitionType}>
            {scene.visual_type === "illustration_diagram" ? (
              <IllustrationDiagramView
                credit={imageCredit}
                caption={vspec.image_caption || vspec.headline}
                callouts={vspec.diagram_callouts}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : scene.visual_type === "earth_3d" ? (
              <Earth3DView
                mapData={mapData}
                sceneGeo={sceneGeo}
                highlightRegionName={vspec.highlight_region_name}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : scene.visual_type === "map_historical_compare" ? (
              <HistoricalMapCompare
                mapData={mapData}
                sceneGeo={sceneGeo}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : scene.visual_type === "map_coastline_glow" ? (
              <CoastlineGlowMap
                mapData={mapData}
                sceneGeo={sceneGeo}
                headline={vspec.headline}
                highlightRegionName={vspec.highlight_region_name}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : scene.visual_type === "map_vector_compare" ? (
              <VectorCompareMap
                mapData={mapData}
                sceneGeo={sceneGeo}
                headline={vspec.headline}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : scene.visual_type === "map_hydrology" ? (
              <HydrologicalMap
                mapData={mapData}
                sceneGeo={sceneGeo}
                headline={vspec.headline}
                highlightRegionName={vspec.highlight_region_name}
                calloutValue={vspec.callout_value}
                calloutLabel={vspec.callout_label}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : scene.visual_type === "map_choropleth" ? (
              <ChoroplethRankingMap
                mapData={mapData}
                sceneGeo={sceneGeo}
                headline={vspec.headline}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : scene.visual_type === "map_night_lights" ? (
              <NightLightMap
                mapData={mapData}
                sceneGeo={sceneGeo}
                headline={vspec.headline}
                highlightRegionName={vspec.highlight_region_name}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : (
              <MapLayer
                mapData={mapData}
                sceneGeo={sceneGeo}
                highlightRegionName={vspec.highlight_region_name}
                assetBase={assetBase}
                durationFrames={contentFrames}
                dimForOverlay={hasOverlayPanel}
                hasElevationLegend={scene.visual_type === "map_elevation"}
                hasMapBarOverlay={isMapBar}
                hasTerrainProfile={scene.visual_type === "terrain_profile"}
                compactHeader={compactNumericHeader}
              >
                {sceneGeo?.routes ? (
                  <RouteAnimation
                    routes={sceneGeo.routes}
                    durationFrames={contentFrames}
                    showLabels={false}
                    showCoastlineHighlight={Boolean(sceneGeo?.show_coastline_highlight)}
                  />
                ) : null}
              </MapLayer>
            )}

            <ElevationLayer visible={scene.visual_type === "map_elevation"} />

            {scene.visual_type === "terrain_profile" ? (
              <TerrainProfileView
                profile={sceneGeo?.elevation_profile}
                durationFrames={contentFrames}
              />
            ) : null}

            {scene.visual_type === "mesh_chart" ? (
              <MeshAndChart
                chartData={vspec.chart_data}
                sourceCitation={vspec.source_citation}
                highlightRegionName={vspec.highlight_region_name}
              />
            ) : null}

            {scene.visual_type === "timeline" ? (
              <TimelineBand
                events={vspec.timeline_events}
                title={vspec.headline}
                subtitle={vspec.callout_label || vspec.callout_value}
                durationFrames={contentFrames}
              />
            ) : null}

            {scene.visual_type === "literature_quote" ? (
              <LiteratureCard
                card={vspec.literature_card}
                imageCredit={imageCredit}
                linkedSource={linkedSource}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : null}

            {scene.visual_type === "photo_archive" || scene.visual_type === "document_archive" ? (
              <DocumentArchiveView
                credit={imageCredit}
                caption={vspec.image_caption}
                documentMeta={vspec.document_meta}
                isDocumentMode={scene.visual_type === "document_archive"}
                assetBase={assetBase}
                durationFrames={contentFrames}
                keyPoints={
                  visualOnly ? undefined : buildKeyPointCues(scene.highlight_tokens, timing.subtitle_chunks, cardFrames)
                }
                motionSeed={scene.scene_id}
              />
            ) : null}

            {scene.visual_type === "comparison_split" ? (
              <ComparisonSplitPanel
                scene={scene}
                primaryCredit={imageCredit}
                secondaryCredit={secondaryImageCredit}
                assetBase={assetBase}
                durationFrames={contentFrames}
              />
            ) : null}

            {scene.visual_type === "summary_card" ? <SummaryCardPanel scene={scene} /> : null}

            {!hideNumericHeader ? (
              <NumericCounter
                headline={vspec.headline}
                calloutValue={vspec.callout_value}
                calloutLabel={vspec.callout_label}
                counter={vspec.counter}
                compact={compactNumericHeader}
                onLightBg={isLightHeader}
                badge={beatBadge}
              />
            ) : null}
          </SceneTransitionIn>
        </Sequence>
      )}

      {!visualOnly && !inChapterCard && !showEndCredits && !showEndCard && scene.item_index && scene.item_total ? (
        <div
          style={{
            position: "absolute",
            right: 118,
            top: 34,
            backgroundColor: "rgba(16, 24, 36, 0.86)",
            border: `2px solid ${TOCHI_THEME.accentYellow}`,
            borderRadius: 999,
            padding: "6px 18px",
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontSize: 22,
            fontWeight: TOCHI_THEME.weightBlack,
            color: TOCHI_THEME.accentYellow,
            boxShadow: "0 6px 16px rgba(0, 0, 0, 0.42)",
            zIndex: 31,
          }}
        >
          {scene.item_label || `${scene.item_index} / ${scene.item_total}`}
        </div>
      ) : null}

      {!visualOnly && !inChapterCard && !showEndCredits && !showEndCard ? (
        <TelopSubtitle
          chunks={timing.subtitle_chunks}
          sourceCitation={leftSourceCitation}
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
  sources,
  audioMix,
  assetBase,
  showChapterProgress = true,
  endCard,
}) => {
  useEnsureFontsLoaded();
  const chapterSpans = React.useMemo(() => buildChapterSpans(timings.scenes), [timings.scenes]);
  const narrationVolume = audioMix?.narration_volume ?? 1.0;
  const sceneMap = new Map<string, ScriptScene>();
  for (const sc of script.scenes) {
    sceneMap.set(sc.scene_id, sc);
  }
  const primaryCreditMap = new Map<string, ImageCredit>();
  const secondaryCreditMap = new Map<string, ImageCredit>();
  for (const img of credits.images) {
    if (img.role === "secondary") {
      secondaryCreditMap.set(img.scene_id, img);
    } else {
      primaryCreditMap.set(img.scene_id, img);
    }
  }

  return (
    <AbsoluteFill style={{ backgroundColor: TOCHI_THEME.bgDeep }}>
      <AudioTrackLayer
        script={script}
        timings={timings}
        credits={credits}
        audioMix={audioMix}
        assetBase={assetBase}
      />
      {timings.scenes.map((timing, idx) => {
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
              imageCredit={primaryCreditMap.get(timing.scene_id)}
              secondaryImageCredit={secondaryCreditMap.get(timing.scene_id)}
              sources={sources}
              isLastScene={idx === timings.scenes.length - 1}
              narrationVolume={narrationVolume}
              assetBase={assetBase}
              endCard={endCard}
            />
          </Sequence>
        );
      })}
      <ChapterProgressBar spans={chapterSpans} hidden={!showChapterProgress} />
    </AbsoluteFill>
  );
};
