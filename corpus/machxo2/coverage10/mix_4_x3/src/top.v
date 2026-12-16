module top (clk, i0, i1, i2, o0, o1, o2, o3, o4, o5, o6, o7, o8, o9, o10, o11);
  input clk, i0, i1, i2;
  output o0, o1, o2, o3, o4, o5, o6, o7, o8, o9, o10, o11;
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
  wire [7:0] base1; assign base1 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wcrc161_in; assign wcrc161_in = base1 ^ {8{i1}};
  wire [15:0] crc161_c; crc16 crc161 (.clk(clk), .d(wcrc161_in), .v(i0), .crc(crc161_c));
  wire [7:0] crc161_n; assign crc161_n = crc161_c[7:0];
  wire [7:0] wfsm1_in; assign wfsm1_in = crc161_n ^ {8{i2}};
  wire [2:0] fsm1_st; wire fsm1_y; fsm fsm1 (.clk(clk), .a(wfsm1_in[0]), .b(wfsm1_in[1]), .st(fsm1_st), .y(fsm1_y));
  wire [7:0] fsm1_n; assign fsm1_n = {fsm1_st,wfsm1_in[4:0]};
  wire [7:0] wpwm1_in; assign wpwm1_in = fsm1_n ^ {8{i0}};
  wire pwm1_o; pwm pwm1 (.clk(clk), .duty(wpwm1_in), .o(pwm1_o));
  wire [7:0] pwm1_n; assign pwm1_n = {8{pwm1_o}}^wpwm1_in;
  wire [7:0] base2; assign base2 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wcrc162_in; assign wcrc162_in = base2 ^ {8{i2}};
  wire [15:0] crc162_c; crc16 crc162 (.clk(clk), .d(wcrc162_in), .v(i0), .crc(crc162_c));
  wire [7:0] crc162_n; assign crc162_n = crc162_c[7:0];
  wire [7:0] wfsm2_in; assign wfsm2_in = crc162_n ^ {8{i0}};
  wire [2:0] fsm2_st; wire fsm2_y; fsm fsm2 (.clk(clk), .a(wfsm2_in[0]), .b(wfsm2_in[1]), .st(fsm2_st), .y(fsm2_y));
  wire [7:0] fsm2_n; assign fsm2_n = {fsm2_st,wfsm2_in[4:0]};
  wire [7:0] wpwm2_in; assign wpwm2_in = fsm2_n ^ {8{i1}};
  wire pwm2_o; pwm pwm2 (.clk(clk), .duty(wpwm2_in), .o(pwm2_o));
  wire [7:0] pwm2_n; assign pwm2_n = {8{pwm2_o}}^wpwm2_in;
  assign o0 = crc160_c[0];
  assign o1 = crc160_c[7];
  assign o2 = crc160_c[15];
  assign o3 = fsm0_y;
  assign o4 = pwm0_o;
  assign o5 = crc161_c[0];
  assign o6 = crc161_c[7];
  assign o7 = crc161_c[15];
  assign o8 = fsm1_y;
  assign o9 = pwm1_o;
  assign o10 = crc162_c[0];
  assign o11 = crc162_c[7] ^ crc162_c[15] ^ fsm2_y ^ pwm2_o;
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
