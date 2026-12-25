/* Native layer extraction for generate_sewing_svg.py. Never saves the document. */
(function () {
    var doc = null;
    var previous = app.documents.length ? app.activeDocument : null;
    try {
        var previousInteraction = app.userInteractionLevel;
        try {
            app.userInteractionLevel = UserInteractionLevel.DONTDISPLAYALERTS;
            doc = app.open(new File(__SOURCE__));
        } finally {
            app.userInteractionLevel = previousInteraction;
        }
        var roots = [], lines = [], patternLayers = [], panels = {}, expected = {PANEL_TOP: true, PANEL_LEFT: true, PANEL_RIGHT: true};
        var annotations = [];
        function isDimensions(item) {
            return (item.typename === "Layer" || item.typename === "GroupItem") &&
                /^\s*(deco|dimensions?)([-_ ]+\d+)?\s*$/i.test(item.name || "");
        }
        function findLayers(container) {
            for (var i = 0; i < container.layers.length; i++) {
                var layer = container.layers[i];
                if (isDimensions(layer)) { annotations.push(layer); continue; }
                if (layer.name === "PANEL" || layer.name === "01_PANEL") roots.push(layer);
                if (/^lines$/i.test(layer.name)) lines.push(layer);
                if (layer.name === "Panels") patternLayers.push(layer);
                findLayers(layer);
            }
        }
        findLayers(doc);
        function children(item, callback) {
            var i;
            if (item.typename === "Layer") {
                for (i = 0; i < item.layers.length; i++) {
                    if (!isDimensions(item.layers[i])) callback(item.layers[i]);
                }
            }
            var items = item.typename === "CompoundPathItem" ? item.pathItems : item.pageItems;
            if (items) for (i = 0; i < items.length; i++) {
                if (items[i].parent === item && !isDimensions(items[i])) callback(items[i]);
            }
        }
        function collect(item, paths) {
            if (item.typename === "PathItem") {
                if (item.guides || item.clipping || !item.closed) throw Error("PANEL must contain a closed non-clipping path: " + item.name);
                paths.push(item);
            } else if (item.typename === "Layer" || item.typename === "GroupItem" || item.typename === "CompoundPathItem") {
                if (item.typename === "GroupItem" && item.clipped) throw Error("Clipped PANEL groups are unsupported");
                children(item, function (child) { collect(child, paths); });
            } else throw Error("Unsupported PANEL item: " + item.typename);
        }
        function visit(item) {
            var name = item.name || "";
            if (expected[name]) {
                if (panels[name]) throw Error("Duplicate " + name);
                var paths = [];
                collect(item, paths);
                if (paths.length !== 1) throw Error(name + " requires exactly one contour; found " + paths.length);
                panels[name] = paths[0];
            } else {
                if (name.indexOf("PANEL_") === 0) throw Error("Unexpected panel " + name);
                children(item, visit);
            }
        }
        var board = doc.artboards.getActiveArtboardIndex();
        if (!roots.length && patternLayers.length === 1) {
            var sewingBoards = [];
            for (var n = 0; n < doc.artboards.length; n++) {
                if (/^\s*(拼片|Pattern-pieces)\s*$/i.test(doc.artboards[n].name)) sewingBoards.push(n);
            }
            if (sewingBoards.length === 1) board = sewingBoards[0];
            else if (sewingBoards.length > 1) throw Error("Multiple sewing artboards named 拼片 / Pattern-pieces");
        }
        // Many native files open on a dimension sheet. Prefer a unique
        // cutting board, or the sole board containing the production paths.
        var production = roots.length === 1 ? roots[0] :
            patternLayers.length === 1 ? patternLayers[0] : lines.length === 1 ? lines[0] : null;
        if (production && doc.artboards.length > 1 && !(sewingBoards && sewingBoards.length)) {
            var counts = [], namedBoards = [];
            for (var ib=0; ib<doc.artboards.length; ib++) {
                counts.push(0);
                if (/^\s*(拼片|版型|成品|Pattern-pieces)\s*$/i.test(doc.artboards[ib].name)) namedBoards.push(ib);
            }
            function countPath(it) {
                if (it.typename === "GroupItem" || it.typename === "Layer") return children(it, countPath);
                if (it.typename !== "PathItem" || it.guides || it.clipping || !it.closed) return;
                var box = it.geometricBounds;
                for (var k=0; k<counts.length; k++) {
                    var area = doc.artboards[k].artboardRect;
                    if (box[0]>=area[0]-.1 && box[1]<=area[1]+.1 &&
                        box[2]<=area[2]+.1 && box[3]>=area[3]-.1) counts[k]++;
                }
            }
            children(production, countPath);
            var matching = [];
            for (var ix=0; ix<counts.length; ix++) if (counts[ix]>=2) matching.push(ix);
            if (namedBoards.length===1 && counts[namedBoards[0]]>=2) board=namedBoards[0];
            else if (matching.length===1) board=matching[0];
        }
        var rect = doc.artboards[board].artboardRect;
        var width = rect[2] - rect[0], height = rect[1] - rect[3];
        var scale = Number(doc.scaleFactor) || 1;
        function point(p) { return (p[0] - rect[0]) + "," + (rect[1] - p[1]); }
        function same(a, b) { return Math.abs(a[0]-b[0]) < 1e-8 && Math.abs(a[1]-b[1]) < 1e-8; }
        // Match the trusted Tesla reference and express the physical viewport
        // explicitly in millimetres. Illustrator coordinates are PostScript
        // points (72 pt/in); scaleFactor restores Large Canvas documents.
        // Avoiding a pt viewport also prevents importer-specific pt/DPI rules
        // from shrinking the pattern in Blender.
        var widthMM = width * scale * 25.4 / 72;
        var heightMM = height * scale * 25.4 / 72;
        var xml = '<svg xmlns="http://www.w3.org/2000/svg" width="' + widthMM + 'mm" height="' + heightMM + 'mm" viewBox="0 0 ' + width + ' ' + height + '">';
        function pathData(path) {
            var points = path.pathPoints;
            if (points.length < 2) throw Error("Degenerate " + path.name);
            var data = "M" + point(points[0].anchor);
            for (var j = 0; j < points.length - (path.closed ? 0 : 1); j++) {
                var a = points[j], b = points[(j+1)%points.length];
                if (same(a.anchor, a.rightDirection) && same(b.anchor, b.leftDirection)) data += " L" + point(b.anchor);
                else data += " C" + point(a.rightDirection) + " " + point(b.leftDirection) + " " + point(b.anchor);
            }
            return data + (path.closed ? " Z" : "");
        }
        function paint(path) {
            if (!path.filled || path.opacity === 0) return "none";
            var c = path.fillColor, rgb;
            if (c.typename === "RGBColor") rgb = [c.red, c.green, c.blue];
            else if (c.typename === "CMYKColor") rgb = app.convertSampleColor(ImageColorSpace.CMYK,
                [c.cyan, c.magenta, c.yellow, c.black], ImageColorSpace.RGB, ColorConvertPurpose.defaultpurpose);
            else if (c.typename === "GrayColor") rgb = app.convertSampleColor(ImageColorSpace.GrayScale,
                [c.gray], ImageColorSpace.RGB, ColorConvertPurpose.defaultpurpose);
            else throw Error("Unsupported fabric fill: " + c.typename);
            return "rgb(" + rgb.join(",") + ")";
        }
        function writePiece(item) {
            if (item.hidden || item.opacity === 0 || item.typename === "TextFrame") return;
            if (item.typename === "GroupItem" && !item.clipped) children(item, writePiece);
            else if (item.typename === "PathItem") {
                if (item.guides || !item.closed) return;
                if (item.clipping) throw Error("Clipping path in Pattern-pieces");
                xml += '<path fill="' + paint(item) + '" d="' + pathData(item) + '"/>';
            } else if (item.typename === "CompoundPathItem") {
                var parts = [];
                for (var i = 0; i < item.pathItems.length; i++) {
                    if (!item.pathItems[i].closed) throw Error("Open compound path in Pattern-pieces");
                    parts.push(pathData(item.pathItems[i]));
                }
                if (parts.length) xml += '<path fill="' + paint(item.pathItems[0]) + '" d="' + parts.join(" ") + '"/>';
            } else throw Error("Unsupported Pattern-pieces item: " + item.typename);
        }
        // Anonymous panels are still useful. Restrict fallback to one
        // drawing layer and board, never combine independent artboards.
        function onBoard(item) {
            if (item.typename === "Layer" || (item.typename === "GroupItem" && !item.clipped)) {
                children(item, onBoard);
                return;
            }
            if (item.typename !== "PathItem" && item.typename !== "CompoundPathItem") return;
            var bounds = item.geometricBounds;
            if (bounds[0] >= rect[0] - 0.1 && bounds[1] <= rect[1] + 0.1 &&
                bounds[2] <= rect[2] + 0.1 && bounds[3] >= rect[3] - 0.1) writePiece(item);
        }
        if (roots.length === 1) {
            var named = true;
            try { children(roots[0], visit); } catch (e) { named = false; }
            if (named && panels.PANEL_TOP && panels.PANEL_LEFT && panels.PANEL_RIGHT) {
                var names = ["PANEL_TOP", "PANEL_LEFT", "PANEL_RIGHT"];
                for (var k = 0; k < names.length; k++) {
                    var name = names[k], path = panels[name];
                    if (path.pathPoints.length < 3) throw Error("Degenerate " + name);
                    xml += '<path id="' + name + '" d="' + pathData(path) + '"/>';
                }
            } else onBoard(roots[0]);
        } else if (!roots.length && !patternLayers.length && lines.length === 1) {
            onBoard(lines[0]);
        } else if (!roots.length && patternLayers.length === 1) {
            // Copies on other artboards may represent different layouts of the same cover.
            var groups = [];
            function findPattern(item) {
                if (item.typename !== "GroupItem" && item.typename !== "Layer") return;
                if (item.hidden || (item.typename === "Layer" && !item.visible)) return;
                if (item.typename === "GroupItem" && item.name === "Pattern-pieces") {
                    var box = item.geometricBounds;
                    if (box[0] >= rect[0] - 0.01 && box[1] <= rect[1] + 0.01 &&
                        box[2] <= rect[2] + 0.01 && box[3] >= rect[3] - 0.01) groups.push(item);
                } else children(item, findPattern);
            }
            children(patternLayers[0], findPattern);
            if (!groups.length) onBoard(patternLayers[0]);
            else if (groups.length !== 1) throw Error("Expected one complete Pattern-pieces group on artboard " + doc.artboards[board].name + "; found " + groups.length);
            if (groups.length === 1) {
            xml += '<g id="Pattern-pieces">';
            writePiece(groups[0]);
            xml += '</g>';
            }
        } else {
            throw Error("Expected one PANEL / 01_PANEL layer or a Panels layer containing Pattern-pieces");
        }
        if (xml.indexOf('<path ') < 0) throw Error('No closed panels on selected artboard');
        function writeArtwork(item) {
            if (item.hidden || item.opacity === 0) return;
            if (item.typename === "Layer" && !item.visible) return;
            if (item.typename === "Layer" || item.typename === "GroupItem" || item.typename === "CompoundPathItem") {
                children(item, writeArtwork);
                return;
            }
            var b = item.geometricBounds;
            var x = (b[0]+b[2])/2, y = (b[1]+b[3])/2;
            if (x < rect[0] || x > rect[2] || y > rect[1] || y < rect[3]) return;
            if (item.typename === "PathItem" && !item.guides && !item.clipping && item.pathPoints.length >= 2) {
                xml += '<path stroke-width="' + (item.stroked ? item.strokeWidth : 0) + '" d="' + pathData(item) + '"/>';
            } else if (item.typename === "TextFrame" && /^\s*[\d.]+\s*(mm|cm)?\s*$/i.test(item.contents)) {
                xml += '<text x="' + (x-rect[0]) + '" y="' + (rect[1]-y) + '">' + item.contents + '</text>';
            }
        }
        for (var ai = 0; ai < annotations.length; ai++) {
            xml += '<g id="' + (/^\s*deco/i.test(annotations[ai].name) ? 'Deco' : 'Dimensions') + '">';
            writeArtwork(annotations[ai]);
            xml += '</g>';
        }
        xml += '</svg>';
        var output = new File(__OUTPUT__);
        output.encoding = "UTF-8";
        if (!output.open("w")) throw Error("Cannot write PANEL extraction");
        output.write(xml);
        output.close();
        return "OK";
    } catch (error) {
        return "ERROR: " + error.message;
    } finally {
        if (doc) doc.close(SaveOptions.DONOTSAVECHANGES);
        if (previous) previous.activate();
    }
})();
