use unicorn_engine::{
    RegisterARM64::{D0, D1, X0},
    Unicorn,
    unicorn_const::Prot,
};

use crate::{
    libsystem::{MATH_BASE, RuntimeData, install_bridge},
    memory::validate_buffer,
    unicorn_error,
};

#[derive(Clone, Copy)]
enum Function {
    Unary(fn(f64) -> f64),
    Binary(fn(f64, f64) -> f64),
    FloatInt(fn(f64, i32) -> f64),
    IntFloat(fn(i32, f64) -> f64),
    FloatLong(fn(f64, i64) -> f64),
    IntOutput(fn(f64) -> (f64, i32)),
    FloatOutput(fn(f64) -> (f64, f64)),
}

use Function::{Binary, FloatInt, FloatLong, FloatOutput, IntFloat, IntOutput, Unary};

const FUNCTIONS: &[(&[u8], Function)] = &[
    (b"___exp10", Unary(libm::exp10)),
    (b"_acos", Unary(libm::acos)),
    (b"_acosh", Unary(libm::acosh)),
    (b"_asin", Unary(libm::asin)),
    (b"_asinh", Unary(libm::asinh)),
    (b"_atan", Unary(libm::atan)),
    (b"_atan2", Binary(libm::atan2)),
    (b"_atanh", Unary(libm::atanh)),
    (b"_cbrt", Unary(libm::cbrt)),
    (b"_cos", Unary(libm::cos)),
    (b"_cosh", Unary(libm::cosh)),
    (b"_erf", Unary(libm::erf)),
    (b"_erfc", Unary(libm::erfc)),
    (b"_exp", Unary(libm::exp)),
    (b"_exp2", Unary(libm::exp2)),
    (b"_expm1", Unary(libm::expm1)),
    (b"_fdim", Binary(libm::fdim)),
    (b"_fmod", Binary(libm::fmod)),
    (b"_frexp", IntOutput(libm::frexp)),
    (b"_hypot", Binary(libm::hypot)),
    (b"_j0", Unary(libm::j0)),
    (b"_j1", Unary(libm::j1)),
    (b"_jn", IntFloat(libm::jn)),
    (b"_ldexp", FloatInt(libm::ldexp)),
    (b"_lgamma", Unary(libm::lgamma)),
    (b"_lgamma_r", IntOutput(libm::lgamma_r)),
    (b"_log", Unary(libm::log)),
    (b"_log10", Unary(libm::log10)),
    (b"_log1p", Unary(libm::log1p)),
    (b"_log2", Unary(libm::log2)),
    (b"_logb", Unary(logb)),
    (b"_modf", FloatOutput(libm::modf)),
    (b"_nextafter", Binary(libm::nextafter)),
    // Darwin ARM64 long double has the same representation and ABI as double.
    (b"_nexttoward", Binary(libm::nextafter)),
    (b"_pow", Binary(libm::pow)),
    (b"_remainder", Binary(libm::remainder)),
    (b"_scalbln", FloatLong(scalbln)),
    (b"_sin", Unary(libm::sin)),
    (b"_sinh", Unary(libm::sinh)),
    (b"_tan", Unary(libm::tan)),
    (b"_tanh", Unary(libm::tanh)),
    (b"_tgamma", Unary(libm::tgamma)),
    (b"_y0", Unary(libm::y0)),
    (b"_y1", Unary(libm::y1)),
    (b"_yn", IntFloat(libm::yn)),
];

pub fn symbol_address(name: &[u8]) -> Option<u64> {
    FUNCTIONS
        .iter()
        .position(|(symbol, _)| *symbol == name)
        .map(|index| MATH_BASE + 4 * index as u64)
}

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    for (index, &(_, function)) in FUNCTIONS.iter().enumerate() {
        install_bridge(cpu, MATH_BASE + 4 * index as u64, move |cpu| {
            function.call(cpu)
        })?;
    }
    Ok(())
}

impl Function {
    fn call(self, cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
        let x = f64::from_bits(cpu.reg_read(D0).map_err(unicorn_error)?);
        let result = match self {
            Unary(function) => function(x),
            Binary(function) => {
                let y = f64::from_bits(cpu.reg_read(D1).map_err(unicorn_error)?);
                function(x, y)
            }
            FloatInt(function) => function(x, cpu.reg_read(X0).map_err(unicorn_error)? as i32),
            IntFloat(function) => function(cpu.reg_read(X0).map_err(unicorn_error)? as i32, x),
            FloatLong(function) => function(x, cpu.reg_read(X0).map_err(unicorn_error)? as i64),
            IntOutput(function) => {
                let (value, output) = function(x);
                write_output(cpu, &output.to_le_bytes())?;
                value
            }
            FloatOutput(function) => {
                let (value, output) = function(x);
                write_output(cpu, &output.to_le_bytes())?;
                value
            }
        };
        cpu.reg_write(D0, result.to_bits()).map_err(unicorn_error)
    }
}

fn write_output(cpu: &mut Unicorn<'_, RuntimeData>, value: &[u8]) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    validate_buffer(cpu, address, value.len() as u64, Prot::WRITE)?;
    cpu.mem_write(address, value).map_err(unicorn_error)
}

fn scalbln(x: f64, exponent: i64) -> f64 {
    libm::scalbn(
        x,
        exponent.clamp(i64::from(i32::MIN), i64::from(i32::MAX)) as i32,
    )
}

fn logb(x: f64) -> f64 {
    if x == 0.0 {
        f64::NEG_INFINITY
    } else if !x.is_finite() {
        x.abs()
    } else {
        f64::from(libm::ilogb(x))
    }
}
