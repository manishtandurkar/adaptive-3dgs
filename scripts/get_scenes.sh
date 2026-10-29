#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BASE="https://huggingface.co/datasets/dylanebert/3dgs/resolve/main"

mkdir -p "$ROOT/scenes/bonsai"
if [ ! -f "$ROOT/scenes/bonsai/point_cloud.ply" ]; then
    echo "Downloading bonsai (~309 MB)..."
    curl -L --fail -o "$ROOT/scenes/bonsai/point_cloud.ply" \
        "$BASE/bonsai/point_cloud/iteration_30000/point_cloud.ply"
fi
if [ ! -f "$ROOT/scenes/bonsai/cameras.json" ]; then
    echo "Downloading bonsai cameras.json (~117 KB)..."
    curl -L --fail -o "$ROOT/scenes/bonsai/cameras.json" \
        "$BASE/bonsai/cameras.json"
fi

mkdir -p "$ROOT/scenes/bicycle"
if [ ! -f "$ROOT/scenes/bicycle/point_cloud.ply" ]; then
    echo "Downloading bicycle (~1.5 GB)..."
    curl -L --fail -o "$ROOT/scenes/bicycle/point_cloud.ply" \
        "$BASE/bicycle/point_cloud/iteration_30000/point_cloud.ply"
fi
if [ ! -f "$ROOT/scenes/bicycle/cameras.json" ]; then
    echo "Downloading bicycle cameras.json (~77 KB)..."
    curl -L --fail -o "$ROOT/scenes/bicycle/cameras.json" \
        "$BASE/bicycle/cameras.json"
fi

echo "Scenes ready in $ROOT/scenes"
