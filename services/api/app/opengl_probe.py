"""Prove that this computer can draw with OpenGL without a window: `python opengl_probe.py` prints one line of JSON.

It runs in a process of its own because a broken driver can crash or hang the process that asks. The context is made
the way Manim makes it, and one triangle is drawn and read back."""
import json


def main() -> None:
    import moderngl

    try:
        context = moderngl.create_context(standalone=True)
    except Exception:  # Linux servers without a display.
        context = moderngl.create_context(standalone=True, backend="egl")
    buffer = context.framebuffer(color_attachments=context.texture((8, 8), 4), depth_attachment=context.depth_renderbuffer((8, 8)))
    buffer.use()
    buffer.clear(0, 0, 0, 1)
    program = context.program(
        vertex_shader="#version 330\nvoid main() { gl_Position = vec4(vec2(gl_VertexID == 1, gl_VertexID == 2) * 4.0 - 1.0, 0.0, 1.0); }",
        fragment_shader="#version 330\nout vec4 color;\nvoid main() { color = vec4(0.0, 1.0, 0.0, 1.0); }")
    context.vertex_array(program, []).render(moderngl.TRIANGLES, vertices=3)
    drawn = buffer.read(components=4)[:4] == bytes((0, 255, 0, 255))
    print(json.dumps({"drawn": drawn, "renderer": context.info["GL_RENDERER"], "version": context.info["GL_VERSION"],
                      "samples": context.max_samples}))


if __name__ == "__main__":
    main()
