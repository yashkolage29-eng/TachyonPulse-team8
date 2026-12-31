// d3-flame-graph ships no types. Only the parts this app uses.
declare module 'd3-flame-graph' {
    import type {HierarchyRectangularNode} from 'd3-hierarchy'

    export interface FlameDatum {
        name: string
        value: number
        children?: FlameDatum[]
        // Differential graph only (dashboard/src/diff.ts DiffNode).
        base?: number
        cand?: number
        delta?: number
    }

    export type FlameNode = HierarchyRectangularNode<FlameDatum>

    export interface FlameGraph {
        (selection: unknown): void
        width(px: number): FlameGraph
        cellHeight(px: number): FlameGraph
        minFrameSize(px: number): FlameGraph
        transitionDuration(ms: number): FlameGraph
        selfValue(enabled: boolean): FlameGraph
        sort(enabled: boolean): FlameGraph
        inverted(enabled: boolean): FlameGraph
        setColorMapper(fn: (d: FlameNode, originalColor: string) => string): FlameGraph
        onHover(fn: (d: FlameNode) => void): FlameGraph
        onClick(fn: (d: FlameNode) => void): FlameGraph
        update(data?: FlameDatum): FlameGraph
        zoomTo(d: FlameNode): void
        resetZoom(): void
        destroy(): FlameGraph
    }
    export default function flamegraph(): FlameGraph
}