using System.Collections.Generic;
using UnityEngine;

// Sub-region splitting and Representative Point selection for StablePlacementFinder.
// Pure geometry on already-extracted valid sample points (no physics queries, no scene access),
// so every returned point is one of the stable sample points that Unity extracted beforehand.
public static class RegionSubdivider
{
    private const int CellIndexOffset = 1 << 20;
    private const long CellKeyStride = 1L << 24;

    // Splits one connected region (cluster of valid sample points) into sub-regions on a world-aligned XZ grid.
    // - The grid is anchored at (anchorX, anchorZ) (the support collider's min corner), so cell identity does not
    //   depend on where obstacles are placed.
    // - Regions whose largest XZ extent is <= cellSize * minExtentFactor are returned unchanged.
    // - Cells with fewer than minPoints samples are dropped (same rule as the existing minPointsPerRegion).
    // - Sub-regions are ordered by cell (x ascending, then z ascending) so region ids are deterministic.
    // - If every cell would be dropped, the original region is returned unsplit (a region is never lost).
    public static List<List<Vector3>> Split(
        List<Vector3> points, float anchorX, float anchorZ, float cellSize, float minExtentFactor, int minPoints)
    {
        var result = new List<List<Vector3>>();
        if (points == null || points.Count == 0)
            return result;

        if (cellSize <= 0f)
        {
            result.Add(points);
            return result;
        }

        float minX = points[0].x, maxX = points[0].x;
        float minZ = points[0].z, maxZ = points[0].z;
        for (int i = 1; i < points.Count; i++)
        {
            Vector3 p = points[i];
            if (p.x < minX) minX = p.x;
            if (p.x > maxX) maxX = p.x;
            if (p.z < minZ) minZ = p.z;
            if (p.z > maxZ) maxZ = p.z;
        }

        float extent = Mathf.Max(maxX - minX, maxZ - minZ);
        if (extent <= cellSize * minExtentFactor)
        {
            result.Add(points);
            return result;
        }

        var cells = new Dictionary<long, List<Vector3>>();
        for (int i = 0; i < points.Count; i++)
        {
            Vector3 p = points[i];
            int ix = Mathf.FloorToInt((p.x - anchorX) / cellSize) + CellIndexOffset;
            int iz = Mathf.FloorToInt((p.z - anchorZ) / cellSize) + CellIndexOffset;
            long key = (long)ix * CellKeyStride + iz;

            List<Vector3> cell;
            if (!cells.TryGetValue(key, out cell))
            {
                cell = new List<Vector3>();
                cells[key] = cell;
            }
            cell.Add(p);
        }

        var keys = new List<long>(cells.Keys);
        keys.Sort();

        foreach (long key in keys)
        {
            if (cells[key].Count >= minPoints)
                result.Add(cells[key]);
        }

        if (result.Count == 0)
            result.Add(points);

        return result;
    }

    // Representative Point = the valid sample point closest to the region's centroid.
    // The returned point is always an element of 'points' (i.e. a point that already passed the stability checks),
    // unlike the plain centroid, which can fall into an obstacle hole or off a non-convex region.
    public static Vector3 PickRepresentativePoint(List<Vector3> points)
    {
        if (points == null || points.Count == 0)
            return Vector3.zero;

        Vector3 sum = Vector3.zero;
        for (int i = 0; i < points.Count; i++)
            sum += points[i];
        Vector3 centroid = sum / points.Count;

        Vector3 best = points[0];
        float bestSqr = float.MaxValue;
        for (int i = 0; i < points.Count; i++)
        {
            float dx = points[i].x - centroid.x;
            float dz = points[i].z - centroid.z;
            float sqr = dx * dx + dz * dz;
            if (sqr < bestSqr)
            {
                bestSqr = sqr;
                best = points[i];
            }
        }

        return best;
    }
}
