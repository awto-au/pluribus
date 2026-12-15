module top (
    input wire a0,
    input wire a1,
    input wire a2,
    input wire a3,
    input wire a4,
    input wire a5,
    output wire q0,
    output wire q1
);
assign q0 = ^{a0, a1, a2, a3} & a4;
assign q1 = (a0 & a5) | (a1 ^ a2);
endmodule
