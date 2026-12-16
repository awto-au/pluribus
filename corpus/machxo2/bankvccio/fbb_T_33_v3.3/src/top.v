module top (input clk, output q0, inout b0, inout b1, inout b2, inout b3, inout b4, inout b5, inout b6);
  wire o0; reg t0; always @(posedge clk) t0 <= ~t0;
  BB u0 (.I(t0), .T(t1), .O(o0), .B(b0));
  wire o1; reg t1; always @(posedge clk) t1 <= ~t1;
  BB u1 (.I(t1), .T(t2), .O(o1), .B(b1));
  wire o2; reg t2; always @(posedge clk) t2 <= ~t2;
  BB u2 (.I(t2), .T(t3), .O(o2), .B(b2));
  wire o3; reg t3; always @(posedge clk) t3 <= ~t3;
  BB u3 (.I(t3), .T(t4), .O(o3), .B(b3));
  wire o4; reg t4; always @(posedge clk) t4 <= ~t4;
  BB u4 (.I(t4), .T(t5), .O(o4), .B(b4));
  wire o5; reg t5; always @(posedge clk) t5 <= ~t5;
  BB u5 (.I(t5), .T(t6), .O(o5), .B(b5));
  wire o6; reg t6; always @(posedge clk) t6 <= ~t6;
  BB u6 (.I(t6), .T(t0), .O(o6), .B(b6));
  reg r; always @(posedge clk) r <= o0 ^ o1 ^ o2 ^ o3 ^ o4 ^ o5 ^ o6;
  assign q0 = r;
endmodule
