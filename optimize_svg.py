"""将三片式或 Pattern-pieces 多裁片车罩转为 Blender 缝纫 SVG。无参数时打开文件选择窗口。"""

from scripts.illustrator.generate_sewing_svg import main


if __name__ == "__main__":
    main(include_svg=True, compact=True, choose_output=True)
