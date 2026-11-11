from manim import *
import numpy as np

config.frame_rate = 30
config.frame_width = 14.222
config.frame_height = 8.0

class GeneratedScene(Scene):
    def construct(self):
        self.camera.background_color = ManimColor('#0D1822')
        obj_axes = Axes(x_range=[-4.0, 4.0, 1], y_range=[-1.0, 7.0, 1], x_length=8.0, y_length=8.0, axis_config={'color': ManimColor('#879FAF')})
        obj_equation = MathTex('y=x^2', font_size=66, color=ManimColor('#f1c27d')).move_to(np.array([5.0, 2.8, 0.0]))
        obj_parabola = obj_axes.plot(lambda x: x ** 2, x_range=[-2.2, 2.2], color=ManimColor('#62d4c4'))
        obj_shifted_equation = MathTex('y=x^2+2', font_size=66, color=ManimColor('#91d4bd')).move_to(np.array([5.0, 2.8, 0.0]))
        self.play(Create(obj_axes, run_time=1.0, rate_func=rate_functions.linear))
        self.play(Create(obj_parabola, run_time=1.5, rate_func=rate_functions.linear))
        self.play(Write(obj_equation, run_time=1.0, rate_func=rate_functions.linear))
        self.play(obj_parabola.animate.shift(RIGHT * 0.0 + UP * 2.0).build().set_run_time(1.5).set_rate_func(rate_functions.linear))
        self.play(Transform(obj_equation, obj_shifted_equation, run_time=1.0, rate_func=rate_functions.linear))

