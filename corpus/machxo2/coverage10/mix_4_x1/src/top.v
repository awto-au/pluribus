module top (clk, i0, i1, i2, o0, o1, o2, o3, o4);
  input clk, i0, i1, i2;
  output o0, o1, o2, o3, o4;
  wire [7:0] base0; assign base0 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wcrc160_in; assign wcrc160_in = base0 ^ {8{i0}};
  wire [15:0] crc160_c; crc16 crc160 (.clk(clk), .d(wcrc160_in), .v(i0), .crc(crc160_c));
  wire [7:0] crc160_n; assign crc160_n = crc160_c[7:0];
  wire [7:0] wfsm0_in; assign wfsm0_in = crc160_n ^ {8{i1}};
  wire [2:0] fsm0_st; wire fsm0_y; fsm fsm0 (.clk(clk), .a(wfsm0_in[0]), .b(wfsm0_in[1]), .st(fsm0_st), .y(fsm0_y));
  wire [7:0] fsm0_n; assign fsm0_n = {fsm0_st,wfsm0_in[4:0]};
  wire [7:0] wpwm0_in; assign wpwm0_in = fsm0_n ^ {8{i2}};
  wire pwm0_o; pwm pwm0 (.clk(clk), .duty(wpwm0_in), .o(pwm0_o));
  wire [7:0] pwm0_n; assign pwm0_n = {8{pwm0_o}}^wpwm0_in;
  assign o0 = crc160_c[0];
  assign o1 = crc160_c[7];
  assign o2 = crc160_c[15];
  assign o3 = fsm0_y;
  assign o4 = pwm0_o;
endmodule

module crc16 (input clk, input [7:0] d, input v, output reg [15:0] crc);
  integer i; reg [15:0] c;
  always @(posedge clk) if (v) begin c = crc; for (i = 0; i < 8; i = i + 1) c = (c[15] ^ d[i]) ? {c[14:0], 1'b0} ^ 16'h1021 : {c[14:0], 1'b0}; crc <= c; end
endmodule

module fsm (input clk, input a, input b, output reg [2:0] st, output y);
  always @(posedge clk) case (st)
    0: st <= a ? 1 : 0; 1: st <= b ? 2 : (a ? 1 : 0); 2: st <= a ? 3 : 4; 3: st <= b ? 5 : 2; 4: st <= a ^ b ? 5 : 0; 5: st <= 6; 6: st <= a ? 7 : 0; default: st <= 0;
  endcase
  assign y = (st == 5) | (st == 7);
endmodule

module pwm (input clk, input [7:0] duty, output reg o);
  reg [7:0] c = 0; always @(posedge clk) begin c <= c + 1; o <= (c < duty); end
endmodule
