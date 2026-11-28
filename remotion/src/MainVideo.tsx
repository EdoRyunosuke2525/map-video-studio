import React from "react";
import { AbsoluteFill, Audio, Img, Sequence, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { AudioTrackLayer } from "./components/AudioTrackLayer";
import { ChapterCard } from "./components/ChapterCard";
import { ChoroplethRankingMap } from "./components/ChoroplethRankingMap";
import { CoastlineGlowMap } from "./components/CoastlineGlowMap";
import { DocumentArchiveView } from "./components/DocumentArchiveView";
import { Earth3DView } from "./components/Earth3DView";
import { ElevationLayer } from "./components/ElevationLayer";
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
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "./theme";
import {
  DocumentaryProps,
  ImageCredit,
  ProjectedSceneGeo,
  SceneTiming,
  ScriptScene,
  SourcesData,
} from "./types";

interface SceneViewProps {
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
}

const ComparisonSplitPanel: React.FC<{
  scene: ScriptScene;
  primaryCredit?: ImageCredit;
  secondaryCredit?: ImageCredit;
  assetBase: string;
}> = ({ scene, primaryCredit, secondaryCredit, assetBase }) => {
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

  const showPrimaryBadge = Boolean(
    primaryCredit?.is_ai_generated || primaryCredit?.media_kind === "illustration"
  );
  const showSecondaryBadge = Boolean(
    secondaryCredit?.is_ai_generated || secondaryCredit?.media_kind === "illustration"
  );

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
        gap: 20,
        fontFamily: TOCHI_THEME.displayFontFamily,
        zIndex: 15,
      }}
    >
      <div
        style={{
          flex: 1,
          height: "100%",
          backgroundColor: TOCHI_THEME.surfaceCard,
          border: `2px solid ${TOCHI_THEME.surfaceBorder}`,
          borderRadius: 12,
          overflow: "hidden",
          display: "flex",
          flexDirection: "column",
          justifyContent: primaryCredit?.local_path ? "flex-start" : "center",
        }}
      >
        {primaryCredit?.local_path ? (
          <div style={{ flex: 1, position: "relative", overflow: "hidden" }}>
            <Img
              src={staticFile(`${assetBase}/${primaryCredit.local_path}`)}
              style={{ width: "100%", height: "100%", objectFit: "cover" }}
            />
            {showPrimaryBadge ? (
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
                  fontSize: 20,
                  fontWeight: TOCHI_THEME.weightBlack,
                }}
              >
                イメージ
              </div>
            ) : null}
          </div>
        ) : null}
        <div style={{ padding: "18px 24px" }}>
          <div
            style={{
              display: "inline-block",
              backgroundColor: TOCHI_THEME.bgDeep,
              border: `1.5px solid ${TOCHI_THEME.textMuted}`,
              color: TOCHI_THEME.textWhite,
              fontSize: 25,
              fontWeight: TOCHI_THEME.weightBlack,
              padding: "5px 16px",
              borderRadius: 8,
              marginBottom: 8,
            }}
          >
            {leftTitle}
          </div>
          <div style={{ fontSize: 27, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.textWhite, lineHeight: 1.4 }}>
            {leftBody}
          </div>
        </div>
      </div>

      <div
        style={{
          fontSize: 52,
          fontWeight: TOCHI_THEME.weightBlack,
          color: TOCHI_THEME.accentYellow,
        }}
      >
        →
      </div>

      <div
        style={{
          flex: 1,
          height: "100%",
          backgroundColor: TOCHI_THEME.surfaceCard,
          border: `2.5px solid ${TOCHI_THEME.accentYellow}`,
          borderRadius: 12,
          overflow: "hidden",
          display: "flex",
          flexDirection: "column",
          justifyContent: secondaryCredit?.local_path ? "flex-start" : "center",
        }}
      >
        {secondaryCredit?.local_path ? (
          <div style={{ flex: 1, position: "relative", overflow: "hidden" }}>
            <Img
              src={staticFile(`${assetBase}/${secondaryCredit.local_path}`)}
              style={{ width: "100%", height: "100%", objectFit: "cover" }}
            />
            {showSecondaryBadge ? (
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
                  fontSize: 20,
                  fontWeight: TOCHI_THEME.weightBlack,
                }}
              >
                イメージ
              </div>
            ) : null}
          </div>
        ) : null}
        <div style={{ padding: "18px 24px" }}>
          <div
            style={{
              display: "inline-block",
              backgroundColor: TOCHI_THEME.accentYellow,
              color: TOCHI_THEME.inkPrimary,
              fontSize: 25,
              fontWeight: TOCHI_THEME.weightBlack,
              padding: "5px 16px",
              borderRadius: 8,
              marginBottom: 8,
            }}
          >
            {rightTitle}
          </div>
          <div style={{ fontSize: 27, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.textWhite, lineHeight: 1.4 }}>
            {rightBody}
          </div>
        </div>
      </div>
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
        <div style={{ fontSize: 21, fontWeight: TOCHI_THEME.weightMedium, fontFamily: TOCHI_THEME.fontFamily, color: TOCHI_THEME.textMuted, marginBottom: 24 }}>
          詳細は動画概要欄および 04_assets/sources.json に全件記録しています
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
              <div style={{ fontSize: 21, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.accentYellow }}>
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

const SceneView: React.FC<SceneViewProps> = ({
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
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const cardFrames = timing.show_chapter_card ? timing.chapter_card_frames : 0;
  const narrationOffset = timing.narration_offset_frames ?? cardFrames;
  const inChapterCard = cardFrames > 0 && frame < cardFrames;
  const vspec = scene.visual_spec;
  const contentFrames = Math.max(1, timing.duration_frames - cardFrames);
  const narrationFrames = Math.max(1, timing.duration_frames - narrationOffset);
  const audioEndThreshold = narrationOffset + Math.ceil(timing.audio_duration_sec * fps) + 18;
  const showEndCredits = isLastScene && frame >= audioEndThreshold && timing.duration_frames - frame <= 145;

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

  return (
    <AbsoluteFill style={{ backgroundColor: TOCHI_THEME.bgDeep }}>
      {timing.audio_file ? (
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
      ) : showEndCredits ? (
        <EndCreditsOverlay sources={sources} />
      ) : (
        <Sequence from={cardFrames} durationInFrames={contentFrames}>
          <AbsoluteFill>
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
              />
            ) : null}

            {scene.visual_type === "comparison_split" ? (
              <ComparisonSplitPanel
                scene={scene}
                primaryCredit={imageCredit}
                secondaryCredit={secondaryImageCredit}
                assetBase={assetBase}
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
              />
            ) : null}
          </AbsoluteFill>
        </Sequence>
      )}

      {!inChapterCard && !showEndCredits && scene.item_index && scene.item_total ? (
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

      {!inChapterCard && !showEndCredits ? (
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
}) => {
  useEnsureFontsLoaded();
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
            />
          </Sequence>
        );
      })}
    </AbsoluteFill>
  );
};
